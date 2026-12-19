from src.loop.owner_channel import TOPIC_CHARS, topic_text


def test_a_template_value_is_one_short_line_without_a_closing_stop():
    assert topic_text("Call the bank\n\n\tat 5 pm.") == "Call the bank at 5 pm"
    assert topic_text("") == "" and topic_text(None) == ""
    long = topic_text("word " * 60)
    assert len(long) <= TOPIC_CHARS and long.endswith("…") and "\n" not in long and "  " not in long
