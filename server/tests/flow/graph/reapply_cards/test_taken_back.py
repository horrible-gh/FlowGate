"""The cards of chat work and of pulls run again after they were taken back: a pull, and the whole line
from its first card. A card that reads as done has its work in the source."""
import pytest

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
CHAT = {**TWO, **THREE}


@pytest.mark.parametrize("alias, rounds, left, finished", [
    ("pull", (OTHER,), {**A, **CHAT}, {"b": B}), ("a", ({},), {}, {"a": A, "b": B})], ids=["pull", "first-card"])
def test_a_line_taken_back_and_run_again_has_the_work_of_every_card(taken_back_and_run_again, alias, rounds, left, finished):
    taken_back_and_run_again(alias, rounds, left, finished)
