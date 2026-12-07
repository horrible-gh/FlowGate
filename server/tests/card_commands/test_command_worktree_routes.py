from testkit.seed import card_commands, delivery_gate

OK = {"command": "python ok.py"}
WHERE = {"command": 'python -c "import os; print(os.getcwd())"'}


def run_of(client, flow_id, card, put_commands, finished_run, items):
    assert put_commands(items).status_code == 200
    started = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
    assert started.status_code == 202, started.text
    return finished_run(card)


def test_run_makes_the_worktree_of_a_connected_flow_before_it_runs(client, project, flow, flow_id, card, git_remote,
                                                                   storage_root, command_controller, put_commands,
                                                                   finished_run):
    delivery_gate.connect_git(project, git_remote("main"))
    assert card_commands.registered_worktree(flow) is None

    run = run_of(client, flow_id, card, put_commands, finished_run, [WHERE])

    made = card_commands.registered_worktree(flow)
    assert made is not None and run["status"] == "succeeded", run
    assert run["results"][0]["output_tail"].strip() == str(made.resolve())


def test_run_in_an_existing_worktree_does_not_make_it_again(client, flow, flow_id, card, worktree, command_controller,
                                                            put_commands, finished_run):
    before = card_commands.worktree_state(flow)
    (worktree / "keep.txt").write_text("mine\n", encoding="utf-8")

    run = run_of(client, flow_id, card, put_commands, finished_run, [WHERE])

    assert run["results"][0]["output_tail"].strip() == str(worktree.resolve())
    assert card_commands.worktree_state(flow) == before
    assert (worktree / "keep.txt").read_text(encoding="utf-8") == "mine\n"


def test_run_without_git_integration_runs_in_the_project_source_folder(client, project, flow_id, card, storage_root,
                                                                       command_controller, put_commands,
                                                                       finished_run):
    folder = card_commands.project_source_folder(project)
    card_commands.write_script(folder, "write.py")

    run = run_of(client, flow_id, card, put_commands, finished_run, [{"command": "python write.py"}])

    assert (run["status"], run["succeeded"]) == ("succeeded", 1), run
    assert (folder / "written.txt").read_text(encoding="utf-8") == "hello\n"


def test_run_names_the_missing_source_folder_of_a_project_without_git(client, flow_id, card, storage_root,
                                                                      command_controller, put_commands,
                                                                      finished_run):
    run = run_of(client, flow_id, card, put_commands, finished_run, [OK])

    assert run["results"][0]["output_tail"] == "worktree_unavailable: project_source_missing", run


def test_run_names_why_the_worktree_of_a_connected_flow_could_not_be_made(client, project, flow_id, card, git_remote,
                                                                          storage_root, command_controller,
                                                                          put_commands, finished_run,
                                                                          git_goes_missing):
    delivery_gate.connect_git(project, git_remote("main"))
    git_goes_missing()

    run = run_of(client, flow_id, card, put_commands, finished_run, [OK])

    assert run["status"] == "failed", run
    assert run["results"][0]["output_tail"] == "worktree_unavailable: git_unavailable", run
