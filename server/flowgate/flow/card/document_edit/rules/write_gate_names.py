"""File name and link checks of the write gate's row walk: which rows can match the target files only through
their own name, and the links in a directory.

``write_gate`` imports these names and exports them again, so ``write_gate.<name>`` keeps working; this module
never imports ``write_gate``.
"""
import os
import stat as stat_module

from flowgate.infra.storage import paths as storage_paths


def _plain_name(name):
    """A file name only an alias with another name can reach: links and hard links aside, no other name resolves to
    it. Anything Windows may rewrite or alias (a trailing dot / space, an 8.3 short name, a stream), a dot segment
    and a non-ASCII name (no Unicode normalization here) is not plain."""
    return (bool(name) and name.isascii() and name not in ('.', '..') and name[-1] not in '. '
            and '~' not in name and ':' not in name)


def _name_filter(paths):
    """The casefolded names of the targets when a row can match them only through its own name, else None.

    A: a walk still cost ~0.75-1.1 s for 9,000 rows on the Windows stg host, almost
    all of it building and resolving each row's candidate paths, ~4-7 walks per document write. A row whose file
    name differs from every target name can match only if it is a link (caught by ``_cannot_match``) or a hard link
    of a target (nlink > 1: then every row is walked, as before). A target that is itself a link, or whose name is
    not plain, walks every row too.
    """
    names = set()
    for path in paths:
        if not _plain_name(path.name):
            return None
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        if st is not None and (stat_module.S_ISLNK(st.st_mode) or st.st_nlink > 1
                               or getattr(st, 'st_reparse_tag', 0)):
            return None
        names.add(path.name.casefold())
    return names


def _cannot_match(doc, names, roots, row_links):
    """True when the row's file name is plain, is none of the target names and is no link in its directory.

    The link check lists each of the row's candidate directories once per walk (``row_links``, per project,
    branch and stored parent), so a link with another name towards a target (``links/link.md`` -> the target)
    is still walked and resolved as before.
    """
    stored = doc['file_path'].strip().replace('\\', '/').rstrip('/')
    head, _, name = stored.rpartition('/')
    branch = doc.get('branch') or 'main'
    if not _plain_name(name) or name.casefold() in names or name == branch:
        return False
    key = (doc['project_id'], branch, head)
    links = row_links.get(key)
    if links is None:
        project_id = doc['project_id']
        if project_id not in roots:
            roots[project_id] = storage_paths.get_storage_root(project_id).resolve()
        links = set()
        for candidate in storage_paths.storage_candidate_paths(stored, roots[project_id], branch,
                                                               resolve=lambda p: p):
            links |= _links_in(candidate.parent)
        row_links[key] = links
    return os.path.normcase(name) not in links


def _identity_row(doc):
    """A row whose candidates a stat can follow as resolve does: a plain name and no dot segment."""
    segments = doc['file_path'].strip().replace('\\', '/').rstrip('/').split('/')
    return _plain_name(segments[-1]) and not any(s in ('.', '..') for s in segments)


def _links_in(directory):
    """The normcased names of the links (symbolic links, junctions, other reparse points) in one directory."""
    found = set()
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink() or getattr(entry, 'is_junction', lambda: False)():
                    found.add(os.path.normcase(entry.name))
                    continue
                if os.name == 'nt':
                    try:
                        if getattr(entry.stat(follow_symlinks=False), 'st_reparse_tag', 0):
                            found.add(os.path.normcase(entry.name))
                    except OSError:
                        found.add(os.path.normcase(entry.name))
    except OSError:
        pass  # a missing / unreadable directory holds no link we could follow
    return found
