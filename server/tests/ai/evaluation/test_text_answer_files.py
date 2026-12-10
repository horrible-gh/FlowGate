"""A target that answers in text (an API, a remote API, a remote CLI) gives its files inside the reply. The
worker lays them out where a CLI on this server would have written them, and tells the judge so."""
import pytest

from flowgate.ai.evaluation import answer_files
from testkit.fakes.ai_evaluation import echo_checks, judge_review, judge_task
from testkit.fakes.command_queue import scripted_command_queue  # noqa: F401  (fixture)
from testkit.seed import ai_providers as provider_seed

DIRECTORIES = ("output", "sample-project")
# The judge must write checks (F155 0562475f6); their run on the test line ends as one passing test
# (scripted_command_queue), so these tests stay on the answer files.
PASSING = echo_checks("Ran 1 test in 0.0s\n\nOK\n")
ANSWER = """I fixed the function.

### output/add.py
```python
def add(a, b):
    return a + b
```

**File: `sample-project/calc.py`**

```python
VALUE = 2
```

I would verify it with `python -c "from add import add; assert add(1, 2) == 3"`.
"""


@pytest.fixture
def run(client, evaluation_run, judge, scripted_command_queue):  # noqa: F811
    """``run(target, answer)`` evaluates the target with that scripted answer and returns the settled body."""
    def settle(target, answer):
        evaluation_run.transport.answers(judge_task(checks=PASSING)).answers(answer).answers(judge_review(80))
        started = client.post("/api/v1/ai-evaluations", json={
            "target_provider_id": target["id"], "judge_provider_id": judge["id"]})
        assert started.status_code == 202, started.json()
        evaluation_run.join()
        return client.get(f"/api/v1/ai-evaluations/{started.json()['evaluation_id']}").json()
    return settle


@pytest.fixture
def api_target(store):
    return provider_seed.register_api_provider(name="Text target")


def artifacts(body):
    return {item["path"]: item for item in body["artifacts"]}


def test_files_in_a_text_answer_become_files_of_the_evaluation(run, api_target):
    body = run(api_target, ANSWER)

    found = artifacts(body)
    assert body["lifecycle"] == "completed"
    assert found["output/add.py"]["origin"] == "created"
    assert found["output/add.py"]["excerpt"] == "def add(a, b):\n    return a + b\n"
    assert (found["sample-project/calc.py"]["origin"], found["sample-project/calc.py"]["excerpt"]) == (
        "modified", "VALUE = 2\n")
    assert found["output/RESPONSE.md"]["excerpt"] == f"## Round 1\n\n{ANSWER.rstrip()}\n"


def test_judge_is_told_that_the_target_answered_in_text(run, evaluation_run, api_target):
    run(api_target, ANSWER)

    review_prompt = evaluation_run.transport.prompts[2]
    assert "could not write files itself" in review_prompt
    assert "the commands the TARGET asked for" in review_prompt and "- Round 1: no commands" in review_prompt
    assert "could not run commands or write files" not in review_prompt
    assert "### output/add.py (created" in review_prompt


def test_answer_of_a_cli_on_this_server_is_not_unpacked(run, evaluation_run, target):
    body = run(target, ANSWER)

    found = artifacts(body)
    assert body["lifecycle"] == "completed"
    assert "output/add.py" not in found and "output/RESPONSE.md" not in found
    assert found["sample-project/calc.py"]["origin"] == "unchanged"
    assert "could not run commands or write files" not in evaluation_run.transport.prompts[2]


@pytest.mark.parametrize("label", [
    "../escape.py", "output/../../escape.py", "/etc/passwd", "instruction.md", "expected-constraints.json",
    "output/.hidden", "elsewhere/add.py", "output/RESPONSE.md"])
def test_text_answer_writes_nothing_outside_the_output_and_sample_folders(run, api_target, label):
    answer = f"### {label}\n```\nOVERWRITTEN\n```\n"

    body = run(api_target, answer)

    found = artifacts(body)
    assert body["lifecycle"] == "completed"
    assert sorted(found) == ["expected-constraints.json", "instruction.md", "output/RESPONSE.md",
                             "sample-project/calc.py"]
    assert all(item["origin"] == "unchanged" for path, item in found.items() if path != "output/RESPONSE.md")
    assert found["output/RESPONSE.md"]["excerpt"] == f"## Round 1\n\n{answer.rstrip()}\n"


@pytest.mark.parametrize("label", [
    "eval_abc/output/add.py", "### eval_abc/output/add.py", "**`eval_abc/output/add.py`**", "File: output/add.py",
    "- `./output/add.py` (new)", "2. output/add.py:", "파일: eval_abc\\output\\add.py"])
def test_path_line_above_a_code_block_names_the_file(label):
    files = answer_files.files_in_answer(f"{label}\n\n```python\nx = 1\n```\n", "eval_abc", DIRECTORIES)

    assert files == {"output/add.py": "x = 1\n"}


@pytest.mark.parametrize("text", [
    "Run `python output/add.py` and see:\n```\n3\n```\n",          # prose that mentions a path
    "### output/add.py\n\nSome explanation.\n\n```\nx = 1\n```\n",  # the path is not right above the block
    "### output/add.py\n```python\nx = 1\n",                        # cut off: the block never closes
    "```\nx = 1\n```\n",                                            # no path at all
    "### other_eval/output/add.py\n```\nx = 1\n```\n",              # another evaluation's folder
])
def test_block_without_its_own_path_line_is_not_a_file(text):
    assert answer_files.files_in_answer(text, "eval_abc", DIRECTORIES) == {}


def test_later_block_for_the_same_path_replaces_the_earlier_one_and_fences_may_be_longer():
    text = "### output/a.md\n````\nold\n````\n\n### output/a.md\n````markdown\n```\ninner\n```\n````\n"

    assert answer_files.files_in_answer(text, "eval_abc", DIRECTORIES) == {"output/a.md": "```\ninner\n```\n"}


MIXED_ANSWER = """I wrote the program.

### eval_1/output/app.py
```python
print('hi')
```

`eval_1/sample-project/a.py`:
````
x = 2
```inner```
````

**eval_1/checks/evil.py**
```
import os
```

eval_1/output/../../escape.py
```
x
```

eval_1/output/RESPONSE.md
```
overwritten
```

output/notes.txt
```
first
```

output/notes.txt (new)
~~~
second
~~~

```
no path before this block
```
"""


def test_files_of_a_mixed_answer_are_read_from_their_path_and_fence_inside_the_two_folders_only():
    files = answer_files.files_in_answer(MIXED_ANSWER, "eval_1", DIRECTORIES)

    assert files == {"output/app.py": "print('hi')\n", "sample-project/a.py": "x = 2\n```inner```\n",
                     "output/RESPONSE.md": "overwritten\n", "output/notes.txt": "second\n"}
