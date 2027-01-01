"""Pat imports people in lemlist himself since 1 January 2027 (by_hand in config/lemlist.json). The tests of the buttons go on, so that they still work on the day he wants them back. tests/test_by_hand.py tests the way of today."""
from agents import lemlist

lemlist.CFG["by_hand"] = False
