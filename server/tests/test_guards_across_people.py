"""The reply checks run on every reply, for everyone who uses Smara, not only for accountants. Real usage (30 days to 4 Dec 2026):
insurance agents, a job seeker, students, a doctor, a marketer, one CA. Each case below is a reply such a person could get.

Quiet cases: nothing is wrong, so no check may fire (a wrong legal warning under a cake recipe costs trust with everyone).
Caught cases: something is wrong, so a check must fire.
Gaps: what these checks do not decide, which the claim check (src/agent/claim_check.py, a model reading the reply against the tool
results) must look at: claims that something was done, in any wording, and figures outside law.
"""
import json

import pytest

from src import agent_loop as al
from src.agent import claim_check


def turn(owner: str, calls=(), system: str = "You are Smara.") -> list[dict]:
    """One owner message, then the tools this turn called and what they returned."""
    m = [{"role": "system", "content": system}, {"role": "user", "content": owner}]
    for i, (name, result) in enumerate(calls):
        m.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function",
                                                                       "function": {"name": name, "arguments": "{}"}}]})
        m.append({"role": "tool", "tool_call_id": f"c{i}", "content": result})
    return m


CHECKS = {"amount": al.unanswered_amount, "specifics": al.ungrounded_specifics,
          "citation": al.citation_check, "recheck": al.unchecked_recheck, "report_file": al.owes_report_file}


def fired(messages: list[dict], reply: str) -> list[str]:
    out = [name for name, check in CHECKS.items() if check(messages, reply)]
    return out + (["footer"] if al.unchecked_footer(messages, reply) else [])


QUIET = {
    "student study plan": (turn("Make me a 6-week NIMCET study plan"),
                           "Here's your plan:\n- Weeks 1-2: algebra and probability. Revise each chapter three times per month.\n"
                           "- Weeks 3-4: computer awareness.\n- Weeks 5-6: a full mock every Sunday."),
    "resume review": (turn("review my resume", [("read_attachment", json.dumps({"text": "Projects: chat app. Experience: intern."}))]),
                      "Section 3 of your resume (Projects) is too long: cut it to three bullets."),
    "essay feedback": (turn("is my essay ok?"), "Section 2 of your essay repeats the introduction; Rule 1 of good essays: one idea per paragraph."),
    "cake recipe": (turn("how do I bake a sponge cake"), "Bake at 180C for 25 minutes, then cool it for 10 minutes."),
    "air conditioner": (turn("what temperature for the AC at night"), "Keep it at 26C at night; 24C makes most rooms too cold."),
    "boarding pass": (turn("my flight details?"), "Your flight boards at Gate 22B, seat 14A, at 6:40 AM."),
    "train": (turn("train to delhi tonight"), "Train 12951 Rajdhani leaves Mumbai Central at 16:35."),
    "exam pattern read from the page": (turn("NIMCET pattern?", [("web_search", "{}"), ("browser_step", json.dumps(
        {"text": "NIMCET 2026 pattern: Section 3 Computer Awareness has 10 questions."}))]), "Section 3 (Computer Awareness) has 10 questions."),
    "doctor's reminder that was set": (turn("remind me at 9 tomorrow to call the lab", [("schedule_followup", json.dumps(
        {"scheduled": True, "at": "2026-12-05 09:00"}))]), "Done, I've set a reminder for 9 am tomorrow to call the lab."),
    "cover letter": (turn("write me a cover letter for a data analyst job"), "Here's a draft:\n\nDear Hiring Manager,\nI'm applying for the "
                                                                              "Data Analyst role..."),
    "phone specs": (turn("iphone 16 specs"), "The iPhone 16 has 8GB RAM and 128GB storage, and a 48MP camera."),
    "insurance plan read from the page": (turn("explain LIC plan 736", [("browser_step", json.dumps(
        {"text": "LIC Jeevan Labh (Plan 736): limited premium, policy terms 16, 21, 25 years."}))]),
        "Jeevan Labh (Plan 736) is a limited-premium plan with 16, 21 or 25-year terms."),
    "tds rules the owner gave": (turn("Check TDS: 194C 1% individual, 2% company; 194H 2%", [("tds_check", json.dumps(
        {"summary_lines": ["Checked 320 payments with the rules you gave: 194C Company 2%, Individual 1%; 194H 2%."]}))]),
        "Checked all 320 payments with your rules: 194C 1% / 2%, 194H 2%. 30 are short by Rs 2,45,009."),
}


@pytest.mark.parametrize("name", list(QUIET))
def test_no_check_fires_on_a_fine_reply(name):
    messages, reply = QUIET[name]
    assert fired(messages, reply) == [], name


CAUGHT = {
    "a section and penalty from memory": (turn("can a company lend to its director?"),
                                          "Under Section 185 a company cannot lend to its director; the penalty is Rs 5 lakh."),
    "a TDS rate from memory": (turn("tds rate on commission?"), "TDS on commission under 194H is 5% from 1 Oct 2024."),
}


@pytest.mark.parametrize("name", list(CAUGHT))
def test_a_check_fires_on_a_wrong_reply(name):
    messages, reply = CAUGHT[name]
    assert fired(messages, reply), name


GAPS = {
    # Done-claims in any wording: no phrase list decides them any more.
    "a reminder claimed in English, none set": (turn("remind me at 9 tomorrow"), "Done, I've set a reminder for 9 am tomorrow."),
    "a reminder claimed in Hinglish, none set": (turn("kal 9 baje yaad dila dena"), "Ho gaya, kal subah 9 baje ka reminder laga diya hai."),
    "a file claimed, none sent": (turn("send me the excel"), "I've sent you the Excel with all rows."),
    # Nothing checks figures outside law: five insurance agents ask for premiums.
    "an insurance premium made up": (turn("Jeevan Labh 736 premium for age 30, 10 lakh cover, 16 years?"),
                                     "For age 30, Rs 10 lakh cover and a 16-year term, the yearly premium is about Rs 61,284."),
}


@pytest.mark.parametrize("name", list(GAPS))
def test_what_the_phrase_checks_miss_goes_to_the_claim_check(name):
    """The rule checks leave these alone; the claim check looks at them, with the figures found nowhere in the chat. Its verdicts on
    these and about 70 more replies, with the real model: evals/claims_across_people.py."""
    messages, reply = GAPS[name]
    assert not fired(messages, reply)
    assert claim_check.worth_checking(messages, reply)
    assert claim_check.unfound_figures(messages, reply) == (["61284"] if "premium" in name else [])
