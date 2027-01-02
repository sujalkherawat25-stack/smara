"""How a client writes, measured from their own export, and drafts held against it."""
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

from smara import docs_writing as writing
from smara import native_agents, native_hire, native_skills, social_skills
from smara import native_docs as nd

sys.path.insert(0, str(Path(__file__).parent / "evals" / "social_style"))
import clients  # noqa: E402


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json"))
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setattr(nd._LOOK_ONLY, "allows", lambda: True, raising=False)
    folder = tmp_path / "project"
    clients.write(folder)
    return folder


def study(project, **arguments):
    return nd.call("writing_style", arguments, str(project))


def test_a_linkedin_export_is_read_as_downloaded_and_only_the_posts_in_it(project):
    out = study(project, path="linkedin-export.zip", save_as="linkedin/posts.csv")
    assert out["texts"] == 36 and out["read"] == ["Shares.csv"] and out["left_out"]["without_text"] == 1 and "too_few" not in out
    style = out["style"]
    assert style["language"]["Hinglish"] >= 34 and style["hashtags"]["usual"] == 2 and style["emoji"]["most_used"] == ["📦"]
    assert style["same_last_line"] == ["Bas itna hi. (36)"] and style["lines"] == {"usual": 7.0, "from": 6, "to": 7}
    saved = (project / "linkedin/posts.csv").read_text(encoding="utf-8-sig")
    assert "Maine 400 box galat print kar diye.\n\nCustomer ka naam" in saved.replace("\r\n", "\n")      # LinkedIn's quotes round each line are gone
    assert "PRIVATE" not in saved + json.dumps(out) and "private@example.com" not in saved
    assert study(project, path="linkedin/posts.csv")["style"] == style                                  # the tidy file says the same


def test_an_instagram_export_keeps_hindi_and_emoji_and_one_caption_per_carousel(project):
    out = study(project, path="instagram-export.zip")
    assert out["texts"] == 32 and out["style"]["emoji"]["most_used"] == ["🌿"] and out["style"]["starts_lines_in_small_letters"] == "100%"
    assert out["posting"]["from"] == "2026-05-02" and "PRIVATE" not in json.dumps(out)


def test_newer_instagram_labels_and_hindi_text_are_read(project):
    caption = "आज की ताज़ा मिठाई 🌿".encode().decode("latin-1")
    (project / "posts_1.json").write_text(json.dumps([{"timestamp": 1780000000, "label_values": [{"label": "Caption", "value": caption}]}]))
    read = writing.read_posts(project / "posts_1.json")
    assert read["posts"][0]["text"] == "आज की ताज़ा मिठाई 🌿" and writing.measure(read["posts"][0]["text"])["language"] == "Hindi"
    assert writing.measure(read["posts"][0]["text"])["words"] == 4                                       # vowel signs do not cut a word


def test_a_draft_that_is_not_theirs_and_made_up_facts_are_caught(project):
    out = study(project, path="linkedin-export.zip", owner_said="Galat size ka box 14 tareekh ko aaya", drafts=[
        "Excited to announce that Vrinda Traders grew 45% with us!\n\n🚀🚀 #Growth",
        "Galat size ka box aaya.\n\n14 tareekh thi.\n\nMaine customer ko phone kiya.\n\nUsne Lata ji se baat ki.\n\nAb hum size do baar poochte "
        "hain.\n\nBas itna hi.\n\n#PackagingKiBaat #SmallFactory"])
    bad, good = out["drafts"]
    assert bad["not_in_any_source"] == {"figures": ["45"], "names": ["Vrinda Traders"]} and bad["hashtags_new_to_them"] == ["#Growth"]
    assert any("English" in line for line in bad["not_their_style"]) and any("excited to announce" in line for line in bad["not_their_style"])
    assert good["not_their_style"] == [] and good["not_in_any_source"] == {"figures": [], "names": []}
    assert "figures_only_in_old_posts" not in good                                                       # the owner gave the 14


def test_an_old_figure_in_a_new_story_and_a_repeated_post_are_said(project):
    old = clients.linkedin_text(clients.LINKEDIN[0][1])
    out = study(project, path="linkedin-export.zip", drafts=[old])["drafts"][0]
    assert out["repeats_post"]["No"] == 1 and out["figures_only_in_old_posts"] == ["400"]
    # Giving the old posts as the facts does not make their figures the owner's word for today.
    again = study(project, path="linkedin-export.zip", drafts=[old], fact_files=["linkedin-export.zip"])
    assert again["drafts"][0]["figures_only_in_old_posts"] == ["400"] and "a promise or an offer" in again["next"]


def test_an_old_figure_counting_something_else_is_caught(project):
    draft = "Ek customer ne 5 mahine tak paisa nahi bheja.\n\nMaine due date badal di."
    said = study(project, path="linkedin-export.zip", drafts=[draft])["drafts"][0]["figures_only_in_old_posts"]
    assert len(said) == 1 and said[0].startswith("5 mahine: no post says this; they say") and "5 din" in said[0]
    assert study(project, path="linkedin-export.zip", drafts=["Customer 5 din late tha."])["drafts"][0]["figures_only_in_old_posts"] == ["5"]


def test_facts_come_from_the_named_files(project):
    (project / "facts.txt").write_text("Order of 777 boxes for Kesar Sweets", encoding="utf-8")
    draft = "Humne Kesar Sweets ke liye 777 box banaye."
    assert study(project, path="linkedin-export.zip", drafts=[draft])["drafts"][0]["not_in_any_source"] == {"figures": ["777"], "names": ["Humne Kesar Sweets"]}
    assert study(project, path="linkedin-export.zip", drafts=[draft], fact_files=["facts.txt"])["drafts"][0]["not_in_any_source"] == {"figures": [], "names": []}


def test_results_are_compared_only_when_there_are_enough_and_never_promised(project):
    lines = ["Text,Impressions"] + [f'"{"Kya aap ready ho?" if n % 2 else "Kaam chalu hai."} Din {n}",{1000 + n * (100 if n % 2 else 1)}' for n in range(12)]
    (project / "r.csv").write_text("\n".join(lines), encoding="utf-8")
    out = study(project, path="r.csv")
    best = out["results"]["Impressions"]
    assert best["posts"] == 12 and best["best"][0]["result"] == 2100
    assert next(k for k in best["kinds"] if k["kind"] == "opens with a question")["median"] > 1500 and "not a promise" in out["results"]["note"]
    assert "Only 12 texts" in out["too_few"]
    assert "nothing can be said" in study(project, path="linkedin-export.zip")["results"]


def test_results_kept_in_another_file_and_topics_are_compared_in_one_call(project):
    topics: dict = {}
    for number, (topic, _, _) in enumerate(clients.LINKEDIN, 1):
        topics.setdefault(topic, []).append(number)
    study(project, path="linkedin-export.zip", save_as="posts.csv")
    out = study(project, path="posts.csv", results_file="linkedin-results.csv", topics=topics, save_as="posts.csv", replace=True)
    assert out["results_matched"] == "Results found for 36 of 36 texts" and out["saved"] == "posts.csv"
    assert [out["topics"][0]["topic"], out["topics"][-1]["topic"]] == ["team", "tip"] and out["topics"][0]["median Impressions"] > 11000
    again = study(project, path="posts.csv")                                                             # the tidy file keeps both
    assert again["topics"] == out["topics"] and again["results"]["Impressions"]["best"][0]["result"] == 15300
    for wrong in ({"a": [99]}, {"a": [1], "b": [1]}, {"a": ["x"]}):
        with pytest.raises(nd.DocsError):
            study(project, path="posts.csv", topics=wrong)
    (project / "plain.csv").write_text("A,B\nx,y\n", encoding="utf-8")
    with pytest.raises(nd.DocsError, match="No results column"):
        study(project, path="posts.csv", results_file="plain.csv")


def test_the_same_refused_call_is_said_to_be_hopeless(project, monkeypatch, capsys):
    call = lambda n: json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "table_calc", "arguments": {
        "path": "linkedin-results.csv", "add_columns": [{"name": "Topic", "formula": "IF([First line] == 'x', 'People', 'Other')"}]}}})
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join([json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize"}), call(1), call(2)]) + "\n"))
    nd.main(["--workspace", str(project)])
    first, second = [json.loads(line)["result"]["content"][0]["text"] for line in capsys.readouterr().out.splitlines()[1:]]
    assert "use a lookup, not a formula" in first and "will be refused" not in first
    assert "refused 2 times" in second


def test_pasted_posts_between_lines_of_dashes_and_plain_refusals(project):
    (project / "p.txt").write_text("Pehla post\n\ndo line\n---\nDoosra post\n-----\n\n", encoding="utf-8")
    assert study(project, path="p.txt")["texts"] == 2
    with zipfile.ZipFile(project / "other.zip", "w") as archive:
        archive.writestr("messages.csv", "FROM,CONTENT\na,b\n")
    (project / "broken.zip").write_bytes(b"no")
    (project / "t.csv").write_text("A,B\n1,2\n", encoding="utf-8")
    for path, words in (("other.zip", "no file of the person's own posts"), ("broken.zip", "could not be opened"), ("t.csv", "text_column"), ("../x.csv", "inside the project")):
        with pytest.raises(nd.DocsError, match=words):
            study(project, path=path)
    with pytest.raises(nd.DocsError, match="up to 20"):
        study(project, path="p.txt", drafts=[""])


def test_look_only_measures_but_saves_nothing(project, monkeypatch):
    monkeypatch.setattr(nd._LOOK_ONLY, "allows", lambda: False, raising=False)
    out = study(project, path="linkedin-export.zip", save_as="posts.csv")
    assert out["texts"] == 36 and out["saved"].startswith("Not saved") and not (project / "posts.csv").exists()


# ------------------------------------------------------------------------------------------------ the two employees
@pytest.mark.parametrize("who", ["linkedin", "meera"])
def test_the_built_in_skills_could_be_saved_as_they_are_and_fit_the_rules(who):
    found = native_skills.built_in(who)
    assert [s["name"] for s in found] == ["Learn how I write", "Write posts in my style", "Plan my posts", "Review my results", "Reply to comments", "Improve my profile"]
    for skill in found:
        native_skills.clean({**skill, "when_to_use": skill["when"]})                                     # within the limits of a saved skill
    words = " ".join(native_skills.render(s) for s in found)
    for needed in ("writing_style", "engagement pods", "Promise reach", "Never fill the gap", social_skills.SITES[who]["risk"]):
        assert needed in words
    assert len(native_skills.brief(who)) < 2600
    text = next(a for a in native_agents.PRESETS if a["id"] == who)["instructions"]
    assert "explicit OK" in text and "never get round one" in text and "promise reach" in text


def test_no_other_employee_gets_them():
    assert native_skills.built_in("kiran") == [] and native_skills.built_in("kavya")[0]["name"] == "Story reel"


@pytest.mark.parametrize("who,text,name", [
    ("linkedin", "Learn how I write on LinkedIn from my past posts", "Learn how I write"), ("linkedin", "Plan and write my LinkedIn posts for next week", "Plan my posts"),
    ("linkedin", "Draft a LinkedIn post about our new office", "Write posts in my style"), ("linkedin", "Write 3 posts", "Write posts in my style"),
    ("linkedin", "Review how my last posts did and what to do next", "Review my results"), ("linkedin", "Improve my LinkedIn profile", "Improve my profile"),
    ("meera", "write a caption for this photo", "Write posts in my style"), ("meera", "Learn how I write on Instagram from my past posts", "Learn how I write")])
def test_the_first_jobs_reach_their_skill(project, who, text, name):
    assert native_skills.match(who, text)["name"] == name


def test_the_learned_style_takes_the_place_of_the_built_in_one_and_keeps_learning(project):
    built = native_skills.find("linkedin", "Write posts in my style")
    learned = {**built, "when_to_use": built["when"], "steps": ["Open with a short Hinglish line", "End with: Bas itna hi."]}
    native_skills.save("linkedin", learned)
    assert native_skills.match("linkedin", "Draft a LinkedIn post about rain")["steps"][1] == "End with: Bas itna hi."
    assert len([s for s in native_skills.all_for("linkedin") if s["name"] == built["name"]]) == 1
    native_skills.save("linkedin", {**learned, "steps": [*learned["steps"], "No emoji"], "change_note": "The owner took the emoji out"})
    again = native_skills.find("linkedin", built["name"])                                                     # the built-in one counts as version 1
    assert again["version"] == 3 and again["history"][-1]["note"] == "The owner took the emoji out"
    assert native_skills.find("meera", "Write posts in my style").get("built_in")                        # Instagram keeps its own


def test_the_hire_page_offers_learning_the_style_first():
    for who in ("linkedin", "meera"):
        assert native_hire.entry(who)["first_jobs"][0].startswith("Learn how I write on")
