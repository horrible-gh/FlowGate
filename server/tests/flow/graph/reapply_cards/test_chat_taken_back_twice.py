"""The cards of chat work and of pulls run again after they were taken back: chat work taken back
twice is put into the source again each time, without an AI."""

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))


def test_chat_work_taken_back_twice_and_run_again_is_in_the_source_with_the_work_of_every_card(taken_back_and_run_again):
    taken_back_and_run_again("chat", (OTHER, {}), A, {"b": B})
