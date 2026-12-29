"""Conversation image delivery at the concrete provider boundary."""
import base64
from pathlib import Path
import os
import shutil
import shlex

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.conversation.media import image as images

_i = tables.message_images.c
_l = tables.message_image_links.c

# CLI kinds known to open image files; any other CLI is also told what to answer when it cannot.
_KNOWN_IMAGE_CLIS = frozenset({"claude", "codex"})


class ConversationMention(str):
    """Text plus the already-resolved context window; never recalculate the range."""
    def __new__(cls, text, context):
        value = super().__new__(cls, text)
        value.image_context = context
        return value


def image_count(conversation_id, after_seq, through_seq=None):
    # ``> None`` is an error in SQLAlchemy; in SQL it matches no row.
    window = [sa.null() if after_seq is None else _l.seq > after_seq]
    if through_seq is not None:
        window.append(_l.seq <= through_seq)
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.message_image_links)
        .join(tables.message_images, _i.image_id == _l.image_id)
        .where(_l.conversation_id == conversation_id, *window))
    return int(row["n"]) if row else 0


def copy_notice(context):
    count = image_count(context["conversation_id"], context["after_seq"], **({"through_seq": context["through_seq"]} if context.get("through_seq") is not None else {}))
    if not count:
        return ""
    if context["locale"] == "ko":
        return f"이미지 {count}장은 복사 경로로 전달되지 않음."
    return f"{count} image(s) are not delivered through the copy path."


def _copy(row, scratch):
    root = Path(scratch).resolve(strict=True)
    folder = root / "images"
    if folder.is_symlink() or not folder.resolve().is_relative_to(root):
        raise ValueError("image_scratch_outside_root")
    folder.mkdir(mode=0o700, exist_ok=True)
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[row["media_type"]]
    target = folder / f"{int(row['seq'])}-{int(row['position'])}.{ext}"
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError("image_scratch_outside_root")
    # Exclusive creation prevents following links or truncating existing hardlinks.
    # Retry files are replaced by unlinking the directory entry, never by truncation.
    if target.exists():
        target.unlink()
    no_follow = os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow, 0o600)
    try:
        with os.fdopen(fd, "wb") as dest, open(row["abs_path"], "rb") as source:
            shutil.copyfileobj(source, dest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return str(target)


def codex_image_argument(path):
    """Quote a generated filename for the local shell, never user message text.

    Codex splits comma-separated image arguments even inside quotes. Reject that
    case and cmd.exe expansion characters rather than silently attaching another
    file. Normal scratch paths do not contain these characters.
    """
    if any(c in path for c in (",", "\r", "\n", "\x00")):
        raise ValueError("image_path_not_representable")
    if os.name == "nt":
        if any(c in path for c in ('"', "%", "!")):
            raise ValueError("image_path_not_representable")
        return '"' + path + '"'
    return shlex.quote(path)


def _not_viewed_line(ko):
    return ("이미지를 열 수 없으면 본 것처럼 답하지 말고 볼 수 없었다고 답하십시오." if ko else
            "If you cannot open an image, do not answer as if you had seen it; say that you could not view it.")


def with_reread_notice(prompt, provider, run):
    """A call that starts without images may still meet one when the AI rereads the conversation.

    ``claude`` and ``codex`` open image files and keep their text as it is."""
    context = run.get("message_image_context")
    if not context or provider.get("kind") in _KNOWN_IMAGE_CLIS or not images.provider_accepts_images(provider):
        return prompt
    return prompt + "\n\n" + (
        "대화를 다시 읽다가 발견한 이미지를 열 수 없으면 본 것처럼 답하지 말고 볼 수 없었다고 답하십시오."
        if context["locale"] == "ko" else
        "If you cannot open an image you find when you reread the conversation, do not answer as if you had seen it; "
        "say that you could not view it.")


def _remote_prompt(prompt, provider, run, context, total):
    """Offer authenticated downloads; never send a server-local scratch path."""
    ko = context["locale"] == "ko"
    base = (run.get("api_base_url") or "").rstrip("/")
    rows = images.images_for_window(context["conversation_id"], context["after_seq"], through_seq=context.get("through_seq"))
    lines = ["## 메시지 이미지" if ko else "## Message images"]
    if base:
        for row in rows:
            url = images.conversation_image_url(base, context['conversation_id'], row['image_id'])
            lines.append(f"- Message #{row['seq']}, image {row['position'] + 1} ({row['media_type']}): GET {url}")
        lines.append(
            "위 URL을 이 대화의 Authorization: Bearer 작업 토큰으로 GET하여 현재 작업 디렉터리에 이미지 파일로 저장한 뒤 "
            "Read 또는 view_image 이미지 도구로 반드시 열어 확인하십시오. 토큰은 위 대화 안내에 있습니다. "
            "URL 문자열만 읽고 이미지를 봤다고 하지 마십시오. 다운로드는 토큰을 소모하지 않습니다. 답변 제출 전에 확인하십시오."
            if ko else
            "GET these URLs with the conversation's Authorization: Bearer worker token shown above. "
            "Save the binary responses as image files in your current working directory, then open them with "
            "the Read or view_image image tool before answering. Reading a URL is not viewing its image. "
            "Downloads do not consume the token; download before submitting your reply.")
    else:
        lines.append("Image download unavailable: API base URL is missing.")
    if provider.get("kind") not in _KNOWN_IMAGE_CLIS:
        lines.append(_not_viewed_line(ko))
    offered = len(rows) if base else 0
    omitted = max(0, total - len(rows))
    if omitted:
        lines.append(f"오래된 이미지 {omitted}장은 최근 10장 한도로 제외했습니다." if ko else
                     f"{omitted} older image(s) omitted by the latest-10 limit.")
    # URLs were offered, not a confirmed model download or visual inspection.
    diagnostic = dict(images_total=total, images_delivered=0, images_undelivered=total,
                      images_download_available=offered, images_omitted=omitted,
                      images_copy_failed=0, provider_id=provider.get("id"))
    run.update(diagnostic)
    run.setdefault("message_image_diagnostics", []).append(diagnostic)
    return prompt + "\n\n" + "\n".join(lines)


def provider_prompt(prompt, provider, run):
    # Attempts share a run: clear attachments even on no-context/no-image returns.
    run.pop("message_image_cli_args", None)
    context = run.get("message_image_context")
    if not context:
        return prompt
    if not images.provider_accepts_images(provider):
        return prompt  # An API connection gets the images inside its request (``RequestImages``).
    total = image_count(context["conversation_id"], context["after_seq"], **({"through_seq": context["through_seq"]} if context.get("through_seq") is not None else {}))
    if not total:
        return with_reread_notice(prompt, provider, run)
    if provider.get("exec_location") == "remote":
        return _remote_prompt(prompt, provider, run, context, total)
    ko = context["locale"] == "ko"
    lines = ["## 메시지 이미지" if ko else "## Message images"]
    delivered = 0
    failures = 0
    cli_args = []
    codex = provider.get("kind") == "codex"
    known = provider.get("kind") in _KNOWN_IMAGE_CLIS
    rows = images.images_for_window(context["conversation_id"], context["after_seq"], limit=10, through_seq=context.get("through_seq"))
    omitted = max(0, total - len(rows))
    for row in rows:
        try:
            # Another CLI may read only below its working directory, which is the run scratch.
            path = _copy(row, run["token_scratch_dir"] if known else run["scratch_dir"])
            if codex:
                cli_args.extend(["--image", codex_image_argument(path)])
        except (OSError, ValueError, KeyError):
            failures += 1
            continue
        delivered += 1
        lines.append(f"- 메시지 #{row['seq']}: {path}" if ko else f"- Message #{row['seq']}: {path}")
    if delivered:
        if codex:
            run["message_image_cli_args"] = {"provider_id": provider.get("id"), "args": cli_args}
            lines.append("위 순서의 이미지를 Codex --image 입력으로 첨부합니다." if ko else
                         "These images are attached as Codex --image inputs in the order above.")
        elif known:
            lines.append("이미지 파일을 Read 도구로 열어 확인하십시오." if ko else "Open these image files with the Read tool.")
        else:
            lines.append("이미지 파일을 Read 또는 view_image 같은 이미지 보기 도구로 열어 확인하십시오." if ko else
                         "Open these image files with an image viewing tool such as Read or view_image.")
    if not known:
        lines.append(_not_viewed_line(ko))
    if omitted:
        lines.append(f"오래된 이미지 {omitted}장은 최근 10장 한도로 제외했습니다." if ko else f"{omitted} older image(s) omitted by the latest-10 limit.")
    if failures:
        lines.append(f"이미지 {failures}장은 파일 복사 실패로 전달되지 않음." if ko else f"{failures} image(s) not delivered because file copying failed.")
    diagnostic = dict(images_total=total, images_delivered=delivered,
                      images_undelivered=total-delivered, images_omitted=omitted,
                      images_copy_failed=failures, provider_id=provider.get("id"))
    run.update(diagnostic)
    run.setdefault("message_image_diagnostics", []).append(diagnostic)
    return prompt + "\n\n" + "\n".join(lines)


def image_block(kind, media_type, data):
    """One image as a content part of an API request: Claude's shape for ``claude``, OpenAI's for any other kind."""
    encoded = base64.b64encode(data).decode("ascii")
    if kind == "claude":
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": encoded}}
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}


def _filled(blocks, *texts):
    """Message content of ``blocks`` followed by the texts; without a block it stays plain text."""
    texts = [text for text in texts if text]
    return [*blocks, *({"type": "text", "text": text} for text in texts)] if blocks else "\n\n".join(texts)


# The two limits an image can be left out by, as the notes name them (Korean, English).
_LIMITS = {"latest": ("최근 10장 한도로", "latest-10 limit"), "size": ("요청 크기 한도로", "request size limit")}


class RequestImages:
    """The images in the requests of one API attempt of a chat.

    A holder is the dict whose ``content`` the images go into: a message, or the result block of a Claude tool
    call. Every change is made in the holder itself, so the calls that follow send the same thing. An image is put
    in once. The latest-10 limit and ``max_bytes``, the size of the files together, count all images of the
    conversation together, wherever they came from and in whatever order they were read. The oldest are left out
    first: once a limit keeps an image out, neither it nor an older one is in a later request."""

    def __init__(self, run, provider, conversation_id, locale, max_bytes=None):
        self._run = run
        self._kind = provider.get("kind") or "openai"
        self._conversation_id = conversation_id
        self._ko = locale == "ko"
        self._max_bytes = max_bytes
        self._given = set()
        self._cut = (0, 0)      # (seq, position) of the latest image a limit kept out
        self._cut_limit = ""    # that limit, as the notes name it
        self._blocks = []       # (seq, position, block, file size, image id) of every image now in the conversation
        self._holders = []      # (holder, its own text, number of images it was meant to carry)
        self._follow_ups = []
        self._refused = False
        self._outcomes = {}     # image id -> the key of the record it counts for besides the total, or None
        self._record = {"images_total": 0, "images_delivered": 0, "images_undelivered": 0, "images_omitted": 0,
                        "images_copy_failed": 0, "provider_id": provider.get("id")}
        self.used = False       # an image was in a request of this attempt, also when none is left now
        self.expected = False   # the conversation holds an image the model is told of or may read of, also when
                                # its file cannot be delivered

    @property
    def present(self):
        return bool(self._blocks)

    def expect_before(self, before_seq):
        """The model may read the turns before ``before_seq`` during the run: note whether they hold an image."""
        self.expected = self.expected or image_count(self._conversation_id, 0, before_seq - 1) > 0

    def put(self, holder, turns, shown=None):
        """Put the images of ``turns`` before the text of ``holder``; tells whether the holder changed.

        ``shown``: the text the model gets of these turns; an image it does not name is left alone."""
        found = [(int(turn["seq"]), position, item["image_id"])
                 for turn in turns or [] for position, item in enumerate(turn.get("images") or [], 1)
                 if item["image_id"] not in self._given and (shown is None or item["image_id"] in shown)]
        if not found:
            return False
        self.expected = True
        if self._refused:
            self._count(None, [item[2] for item in found if item[2] not in self._outcomes])
            return False
        newest_first = sorted(found, reverse=True)
        rows = images.linked_rows(
            self._conversation_id, [item[2] for item in newest_first[:images.MAX_WINDOW_IMAGES]])
        parts, failed, kept_out = [], [], []
        for index, (seq, position, image_id) in enumerate(newest_first):
            at = (seq, position)
            later = [item[3] for item in self._blocks if item[:2] > at]
            if at > self._cut and len(later) + len(failed) >= images.MAX_WINDOW_IMAGES:
                self._cut_off(at, "latest")
            if at <= self._cut:
                kept_out = newest_first[index:]
                break
            try:
                data = images.file_path(rows[image_id]).read_bytes()
            except (OSError, KeyError, images.MessageImageError):
                failed.append(image_id)
                continue
            if self._max_bytes is not None and sum(later) + len(data) > self._max_bytes:
                self._cut_off(at, "size")
                kept_out = newest_first[index:]
                break
            block = image_block(self._kind, rows[image_id]["media_type"], data)
            label = f"메시지 #{seq}, 이미지 {position}:" if self._ko else f"Message #{seq}, image {position}:"
            parts[:0] = [{"type": "text", "text": label}, block]
            self._given.add(image_id)
            self._blocks.append((seq, position, block, len(data), image_id))
            self._count("images_delivered", [image_id])
        self._count("images_omitted", [item[2] for item in kept_out])
        self._count("images_copy_failed", failed)
        text = holder["content"]
        holder["content"] = _filled(parts, self._left_out_note(len(kept_out), len(failed)), text)
        if parts:
            self.used = True
            self._holders.append((holder, text, len(found)))
        # Each new image fits together with the later ones, so only images of an earlier ``put`` go here.
        while len(self._blocks) > images.MAX_WINDOW_IMAGES:
            self._cut_off(self._oldest(), "latest")
        while self._max_bytes is not None and sum(item[3] for item in self._blocks) > self._max_bytes:
            self._cut_off(self._oldest(), "size")
        return True

    def put_tool_result(self, message, turns, shown):
        """The images of a tool result. OpenAI takes text only there: they wait for ``follow_ups``."""
        if self._kind == "claude":
            self.put(message["content"][0], turns, shown)
            return
        follow_up = {"role": "user", "content": (
            "위에서 읽은 이전 대화의 이미지에 대한 내용입니다." if self._ko else
            "This is about the images of the earlier turns read above.")}
        if self.put(follow_up, turns, shown):
            self._follow_ups.append(follow_up)

    def follow_ups(self):
        """The messages to send behind all tool results of the turn, once."""
        waiting, self._follow_ups = self._follow_ups, []
        return waiting

    def drop_oldest(self):
        """Replace the oldest image by a note, for a request that is too large; False when there is none."""
        if not self._blocks:
            return False
        self._cut_off(self._oldest(), "size")
        return True

    def _oldest(self):
        return min(item[:2] for item in self._blocks)

    def _cut_off(self, at, limit):
        """Keep the image at ``at`` and all older ones out from now on: those already in the conversation become a
        note that names the ``limit``."""
        self._cut, self._cut_limit = at, _LIMITS[limit][0 if self._ko else 1]
        for item in [item for item in self._blocks if item[:2] <= at]:
            self._blocks.remove(item)
            block = item[2]
            block.clear()
            block.update(type="text", text=(
                f"({self._cut_limit} 이 이미지는 전달하지 못했습니다. 본 것처럼 답하지 마십시오.)" if self._ko else
                f"(This image was left out by the {self._cut_limit}. Do not answer as if you had seen it.)"))
            self._count("images_omitted", [item[4]])

    def note_size_unverified(self):
        """Record that the database did not tell how large a request it takes, so an assumed limit was used."""
        self._record["images_size_unverified"] = True
        self._count()

    def withdraw(self, status):
        """The model server refused the images: every message is plain text again and says so."""
        for holder, text, count in self._holders:
            holder["content"] = _filled([], (
                f"이미지 {count}장이 있으나 모델 서버가 받지 않아 이 모델은 이 대화의 이미지를 볼 수 없습니다. "
                "이미지를 본 것처럼 답하지 말고 볼 수 없었다고 답하십시오." if self._ko else
                f"{count} image(s) are present, but the model server did not accept them: this model cannot view the "
                "images of this conversation. Do not answer as if you had seen them; say that you could not view them."
            ), text)
        self._record.update(images_refused=len(self._blocks), images_refused_status=status)
        self._count(None, [item[4] for item in self._blocks])
        self._blocks, self._holders, self._refused = [], [], True

    def _left_out_note(self, kept_out, failed):
        ko, lines = self._ko, []
        if kept_out:
            lines.append(f"오래된 이미지 {kept_out}장은 {self._cut_limit} 제외했습니다." if ko else
                         f"{kept_out} older image(s) omitted by the {self._cut_limit}.")
        if failed:
            lines.append(f"이미지 {failed}장은 파일을 읽지 못해 전달되지 않음." if ko else
                         f"{failed} image(s) not delivered because the file could not be read.")
        if lines:
            lines.append("전달되지 않은 이미지를 본 것처럼 답하지 마십시오." if ko else
                         "Do not answer as if you had seen an image that was left out.")
        return "\n".join(lines)

    def _count(self, outcome=None, image_ids=()):
        """Note what became of these images and renew the numbers of the record; an image counts once."""
        self._outcomes.update(dict.fromkeys(image_ids, outcome))
        outcomes, record = list(self._outcomes.values()), self._record
        for key in ("images_delivered", "images_omitted", "images_copy_failed"):
            record[key] = outcomes.count(key)
        record["images_total"] = len(outcomes)
        record["images_undelivered"] = record["images_total"] - record["images_delivered"]
        history = self._run.setdefault("message_image_diagnostics", [])
        if not any(item is record for item in history):
            history.append(record)
        self._run.update({key: value for key, value in record.items() if not key.startswith(("images_refused", "images_size"))})


def diagnostic_history(run):
    """Use the durable run history JSON without changing attempt counters in memory."""
    return [{"reason": "message_images", **item}
            for item in run.get("message_image_diagnostics", [])]
