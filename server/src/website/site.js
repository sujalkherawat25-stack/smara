/* Smara public pages. No libraries, no tracking. Everything is readable without this file; it only adds motion. */
(() => {
  const root = document.documentElement;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if ("IntersectionObserver" in window) root.classList.add("js");

  /* Example conversations. All names and figures are made up. */
  const SCENES = [
    [["files", ["GSTR-2B.xlsx", "Purchase register.xlsx"]], ["me", "2B se match karke batao"],
     ["work", ["Reading both files", "Matching bill by bill", "Checking the totals"]],
     ["bot", "*3 bills need a look.*\n• 2 are in your books but not in 2B\n• 1 tax amount differs by ₹1,240"],
     ["doc", "GST match report.pdf"]],
    [["me", "Sharma Traders ko payment reminder bhejna hai"], ["work", ["Looking up the open invoice", "Writing the reminder"]],
     ["draft", "Reminder for Sharma Traders", "Namaste, invoice INV-0912 for ₹48,500 was due on 19 Nov. Please tell us when we can expect it. Thank you."],
     ["bot", "Ready in your own WhatsApp. *You press send.*"]],
    [["voice", "0:21"], ["work", ["Turning the voice note into text", "Building the sheet", "Reading it back"]],
     ["bot", "Done. *3 orders, ₹26,400 in total.*"], ["doc", "Orders today.xlsx"]],
    [["me", "Find 3 label printers under ₹10,000, with links"],
     ["work", ["Searching the web", "Opening the product pages", "Comparing what they say"]],
     ["bot", "Here are *3 options with links.*\nPrices are what each page showed today, so check before you buy."]],
  ];

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const rich = (node, text) => {
    text.split("\n").forEach((line, row) => {
      if (row) node.append(el("br"));
      line.split("*").forEach((part, i) => { if (part) node.append(i % 2 ? el("b", "", part) : document.createTextNode(part)); });
    });
    return node;
  };

  function demo(box) {
    const chat = box.querySelector("[data-chat]");
    const status = box.querySelector("[data-status]");
    const tabs = [...box.querySelectorAll("[data-tabs] button")];
    let run = 0, visible = false, current = 0, started = false;

    const wait = async (ms, id) => {
      let left = calm ? 0 : ms;
      do {
        await new Promise(done => setTimeout(done, Math.min(100, left)));
        if (visible && !document.hidden) left -= 100;
        if (id !== run) throw new Error("stopped");
      } while (left > 0);
    };
    const add = node => { chat.append(node); return node; };

    const steps = {
      me: async ([, text], id) => { add(el("div", "msg me", text)); await wait(900, id); },
      files: async ([, names], id) => {
        const msg = el("div", "msg me file-msg");
        names.forEach(name => msg.append(el("span", "file", name)));
        add(msg); await wait(800, id);
      },
      voice: async ([, length], id) => {
        const msg = el("div", "msg me voice");
        msg.setAttribute("aria-label", "Voice note, " + length);
        for (let i = 0; i < 18; i++) { const bar = el("i"); bar.style.animationDelay = (i % 6) * -0.17 + "s"; msg.append(bar); }
        msg.append(el("b", "", length)); add(msg); await wait(1300, id);
      },
      work: async ([, lines], id) => {
        const dots = add(el("div", "msg bot typing"));
        dots.append(el("i"), el("i"), el("i"));
        status.textContent = "working…";
        await wait(800, id); dots.remove();
        const list = add(el("ul", "msg bot work"));
        for (const line of lines) {
          const item = list.appendChild(el("li", "", line));
          await wait(950, id); item.classList.add("done");
        }
        await wait(350, id); status.textContent = "online";
      },
      bot: async ([, text], id) => { add(rich(el("div", "msg bot"), text)); await wait(1100, id); },
      doc: async ([, name], id) => {
        const msg = el("div", "msg bot doc");
        msg.append(el("span", "doc-icon", name.endsWith(".pdf") ? "PDF" : "XLSX"), el("span", "", name));
        add(msg); await wait(600, id);
      },
      draft: async ([, title, text], id) => {
        const msg = add(el("div", "msg bot draft"));
        const ok = el("span", "ok", "Approve");
        msg.append(el("small", "", title), document.createTextNode(text), ok);
        await wait(2300, id); ok.classList.add("press");
        await wait(250, id); ok.classList.remove("press"); ok.classList.add("sent"); ok.textContent = "✓ Approved by you";
        await wait(800, id);
      },
    };

    const play = async index => {
      const id = ++run;
      current = index;
      tabs.forEach((tab, i) => { tab.classList.toggle("on", i === index); tab.setAttribute("aria-pressed", String(i === index)); });
      chat.textContent = "";
      status.textContent = "online";
      try {
        for (const step of SCENES[index]) await steps[step[0]](step, id);
        if (!calm) { await wait(3600, id); play((index + 1) % SCENES.length); }
      } catch (error) {
        if (error.message !== "stopped") throw error;
      }
    };

    tabs.forEach((tab, i) => tab.addEventListener("click", () => { started = true; visible = true; play(i); }));
    new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible && !started && !calm) { started = true; play(current); }
    }, { threshold: 0.25 }).observe(box);
  }

  function abilities(box) {
    const list = box.querySelector(".ability-list");
    const buttons = [...list.querySelectorAll("button")];
    const panels = [...box.querySelectorAll(".panel")];
    let at = 0, timer = 0, chosen = false, visible = false, held = false;

    const show = index => {
      at = index;
      buttons.forEach((button, i) => { button.classList.toggle("on", i === index); button.setAttribute("aria-pressed", String(i === index)); });
      panels.forEach((panel, i) => { panel.classList.toggle("on", i === index); panel.setAttribute("aria-hidden", String(i !== index)); });
      if (list.scrollWidth > list.clientWidth) list.scrollTo({ left: buttons[index].offsetLeft - list.offsetLeft - 16, behavior: calm ? "auto" : "smooth" });
    };
    const schedule = () => {
      clearTimeout(timer);
      const auto = visible && !held && !chosen && !calm;
      box.classList.remove("auto");
      if (!auto) return;
      void box.offsetWidth;                       // restarts the progress bar
      box.classList.add("auto");
      timer = setTimeout(() => { show((at + 1) % buttons.length); schedule(); }, 8000);
    };

    buttons.forEach((button, i) => button.addEventListener("click", () => { chosen = true; show(i); schedule(); }));
    box.addEventListener("pointerenter", event => { if (event.pointerType === "mouse") { held = true; schedule(); } });
    box.addEventListener("pointerleave", () => { held = false; schedule(); });
    new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; schedule(); }, { threshold: 0.3 }).observe(box);
    show(0);
  }

  function story(box) {
    const job = box.querySelector(".job");
    const items = [...box.querySelectorAll(".story-steps li")];
    const watcher = new IntersectionObserver(entries => entries.forEach(entry => {
      if (!entry.isIntersecting) return;
      const index = items.indexOf(entry.target);
      job.dataset.step = String(index);
      items.forEach((item, i) => item.classList.toggle("on", i === index));
    }), { rootMargin: "-55% 0px -40% 0px" });
    items.forEach(item => watcher.observe(item));
  }

  document.addEventListener("DOMContentLoaded", () => {
    const top = document.querySelector(".top");
    const shade = () => top && top.classList.toggle("scrolled", window.scrollY > 8);
    window.addEventListener("scroll", shade, { passive: true });
    shade();

    // Each moving list is doubled so the loop has no gap; the copy is hidden from screen readers.
    document.querySelectorAll(".marquee ul").forEach(row => [...row.children].forEach(item => {
      const copy = item.cloneNode(true);
      copy.setAttribute("aria-hidden", "true");
      row.append(copy);
    }));

    document.querySelectorAll("[data-copy]").forEach(button => button.addEventListener("click", async () => {
      const link = button.dataset.copy, label = button.textContent;
      try {
        await navigator.clipboard.writeText(link);
        button.textContent = "Link copied ✓";
        setTimeout(() => { button.textContent = label; }, 2200);
      } catch {
        window.prompt("Copy this link", link);
      }
    }));

    if (!("IntersectionObserver" in window)) return;
    const seen = new IntersectionObserver(entries => entries.forEach(entry => {
      if (entry.isIntersecting) { entry.target.classList.add("seen"); seen.unobserve(entry.target); }
    }), { rootMargin: "0px 0px -8% 0px" });
    document.querySelectorAll(".reveal").forEach(node => seen.observe(node));

    document.querySelectorAll("[data-demo]").forEach(demo);
    document.querySelectorAll("[data-abilities]").forEach(abilities);
    document.querySelectorAll("[data-story]").forEach(story);
  });
})();
