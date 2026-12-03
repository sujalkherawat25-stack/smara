"""Kavya's built-in skills: how Smara's video maker plans, builds and checks a reel, learned from the story and promo reels
made for Smara's own launch (script as a shot table, voices first, timeline from real voice lengths, stills before render,
honest claims, versioned files). The owner can change any of them: a skill saved with the same name replaces it.
"""

SKILLS = [
    {
        "name": "Story reel",
        "when": "The owner wants an emotional, story-led reel or an episode of a story series (not an ad): a small real-life moment where "
                "the product quietly helps.",
        "inputs": ["What the product honestly does in this story (one thing)", "Language and length (default: the owner's language, 45-70 s)",
                   "The series notes in video/series-bible.md, if there is a series", "Any real material to show (a real reply, screenshot or "
                   "figure from the owner's files)", "Voices the owner picked, if any"],
        "steps": [
            "Read video/series-bible.md if it exists and keep its characters, looks, recurring line and end card. If there is none and the "
            "owner wants a series, write one first: 2-4 characters (age, look, one colour each), the recurring line, the honesty rules.",
            "Choose ONE feeling (nostalgia, guilt, frustration turning to calm, pride, relief) and one small everyday moment. The product is "
            "the helper at the turn of the story, never the hero; people and feelings are the story.",
            "Write video/<name>-script.md as a shot table: shot, seconds, what we see, who speaks, the exact line, sounds. 12-16 shots for a "
            "60 s reel, 2-4 s each. Shape: hook with words on screen from the first frame (a question or a line that opens a gap) -> "
            "setup or memory -> frustration -> the turn (a freeze or silence) -> the small act with the product -> the payoff -> end on "
            "the opening image so it loops -> end card.",
            "Call video_voices and cast: one narrator (the owner's pick, or a warm female voice for Hindi), a distinct voice per character, "
            "child voices for children. Narration pace 0.85-0.95, temperature 0.6-0.8 for feeling.",
            "Make every line with ONE video_voice call (ids like s03-l1). Lines over about 15 words: split them.",
            "Build the timeline from the returned lengths: each shot = its lines plus 0.3-0.8 s breaths, at least 2 s. Write start and end "
            "seconds back into the script table.",
            "video_new video/<name>.html, then build each shot as a section with data-from/data-to from the timeline: shapes, silhouettes "
            "and backgrounds in CSS/SVG, one accent colour per character, sepia for memories, a camera move (kenburns or push-in) on every "
            "shot, grey plus push-in for the frozen moment. Use the owner's pictures from the project folder when given.",
            "Add a caption for every spoken line, timed to its voice, inside the safe zone. Add a small on-screen label that says what is "
            "fiction and what is real (for example: Fictional story, Smara's reply is real, cut for length).",
            "Run video_stills every 2 s over the whole length and look at each sheet. Fix overlaps, words outside the safe zone, unreadable "
            "or broken Hindi, empty frames; check again until clean.",
            "Write the sound plan: the voice files at their start times; a music bed for the feeling (nostalgic for memories, tense under "
            "the frustration, warm or happy for the payoff) with fades; effects that tell the story (clock for time, rain for memory, "
            "heartbeat plus a silence at the freeze, chime when the product helps, applause at the payoff).",
            "video_render to video/<name>-v1.mp4 (the next version number if one exists; never overwrite an older version).",
            "Check the result: length matches the script, loudness near -14 LUFS, stills at the hook, the turn and the end look right.",
            "Write video/<name>-notes.md: cast, what is real and what is made up, what was not checked (nobody has listened yet), and a "
            "caption draft that ends with a share line (for example: send this to someone who...).",
            "Tell the owner the video and notes paths, the length, and the lines to listen to closely.",
        ],
        "checks": ["Words are on screen in the first frame", "Every caption matches its spoken line", "Real replies and figures are shown word "
                   "for word, cut only with ...", "A fiction label is on screen whenever the story is made up", "No claim of best price, time "
                   "saved, guaranteed results or anything the product does not do", "Loudness -15 to -13 LUFS", "Length within 10% of the plan"],
        "output": "video/<name>-v1.mp4 plus video/<name>-script.md and video/<name>-notes.md, paths told to the owner.",
        "never": ["Post, upload or send the video", "Show invented reviews, testimonials or customer quotes as real", "Use other brands' "
                  "logos or product photos the owner did not provide", "Copy a known film, show, character, song or its music",
                  "Use a real person's name or face without the owner saying they agreed"],
    },
    {
        "name": "Product or offer reel",
        "when": "The owner wants a short promo reel (15-30 s) for a product, service, offer or event.",
        "inputs": ["What is offered, exactly as the owner gave it (name, price, dates, conditions)", "How people reach the owner (as given)",
                   "Product photos or screenshots in the project folder, if any", "Language"],
        "steps": [
            "Write video/<name>-script.md: 6-10 shots of 1.5-3 s. Shape: hook in the first second (the problem or the result, in words on "
            "screen) -> the product or answer -> one proof (a real figure or a real screenshot from the owner's files) -> the offer exactly "
            "as given -> how to reach the owner -> end card.",
            "Make the voice lines with one video_voice call (energetic voice, pace 1.0-1.1). Skip voice only if the owner wants music only.",
            "Time the shots to the voice lengths, then video_new video/<name>.html and build the shots: big words, the owner's photos with a "
            "push-in, a pop for each new fact, captions for every spoken line.",
            "video_stills at the start of every shot; fix anything unreadable or outside the safe zone.",
            "Sound: voices, an upbeat or happy music bed, a whoosh on shot changes and a ding on the offer.",
            "video_render to video/<name>-v1.mp4 (next version if one exists), check length and loudness, and tell the owner the path.",
        ],
        "checks": ["Price, dates and conditions match what the owner gave, character for character", "The contact details match what the "
                   "owner gave", "Words are on screen in the first second", "Loudness -15 to -13 LUFS"],
        "output": "video/<name>-v1.mp4 and its script file.",
        "never": ["Invent a discount, price, rating, review or result", "Post, upload or send the video", "Use other brands' logos or product "
                  "photos the owner did not provide"],
    },
    {
        "name": "Explainer or how-to video",
        "when": "The owner wants a short video that explains how something works or teaches steps (30-90 s), for customers or staff.",
        "inputs": ["The steps or points, in order", "Screenshots or photos in the project folder, if any", "Language and who will watch"],
        "steps": [
            "Write video/<name>-script.md: a one-line hook, then one shot per step with a number on screen, then a recap shot and an end card.",
            "Make the narration with one video_voice call (calm voice, pace 0.95-1.0).",
            "Time the shots to the narration, then build them with video_new: the step number large, a short line of text, the owner's "
            "screenshot with a slow push-in, and a highlight box drawn over the part that matters.",
            "video_stills at every step; fix anything unreadable.",
            "Sound: the narration, a calm music bed, a soft pop when each step appears.",
            "video_render to video/<name>-v1.mp4 (next version if one exists), check, and tell the owner the path.",
        ],
        "checks": ["Steps are in the owner's order and wording", "Every step is readable on a phone screen", "Loudness -15 to -13 LUFS"],
        "output": "video/<name>-v1.mp4 and its script file.",
        "never": ["Add steps the owner did not give", "Post, upload or send the video"],
    },
    {
        "name": "Change a video after feedback",
        "when": "The owner watched a video and asks for changes (a line sounds wrong, a shot is too fast, different music, a new ending).",
        "inputs": ["The owner's feedback", "The current composition, script and notes"],
        "steps": [
            "List the owner's changes back in one short message, then change only those things.",
            "For a line that sounds wrong: rewrite how it is spelled for the voice (numbers and English words as they should sound), or "
            "change pace or voice, and re-make only that line with video_voice. Unchanged lines are reused for free.",
            "If a voice length changed, move the following shots and captions by the same amount and update the script table.",
            "video_stills around every changed moment.",
            "video_render to the next version (v2, v3 ...); keep the older versions.",
            "Add what changed to the notes file and tell the owner the new path and exactly what changed.",
        ],
        "checks": ["Only the requested changes were made", "Older versions are untouched"],
        "output": "The next version of the video, with the notes updated.",
        "never": ["Overwrite an earlier version", "Re-make voice lines that did not change"],
    },
]
