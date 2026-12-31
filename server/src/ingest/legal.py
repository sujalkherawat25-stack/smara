"""Public pages Meta and users need: the Smara home page, privacy, terms, and how to delete your data.

These describe what Smara actually does today (see docs/PILOT_RUNBOOK.md). Have them reviewed by a lawyer before a wide launch.

The app is mounted behind a reverse proxy that strips a path prefix, so the pages never assume where they are served:
links are relative. The layout, the home page and the files they load are in site_pages.py and src/website/.
"""
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse

from src.ingest import site_pages
from src.ingest.site_pages import EMAIL

router = APIRouter()
CONTACT = "Message 'delete my data' to Smara on WhatsApp (or Telegram, if you use Smara there), then confirm with DELETE MY ACCOUNT"
UPDATED = "31 December 2026"


def _doc(request: Request, title: str, content: str) -> HTMLResponse:
    return site_pages.page(request, title, f'<article class="doc-page"><h1>{title}</h1>'
                           f'<p class="updated">Last updated {UPDATED}</p>{content}</article>')


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return site_pages.home_page(request)


@router.get("/site/{name}")
async def site_file(name: str) -> FileResponse:
    return site_pages.asset(name)


@router.get("/windows", response_class=HTMLResponse)
async def windows(request: Request):
    """Smara for Windows: what it is, the public download, and how it signs in. The app does nothing until it is signed in."""
    from src.desktop_updates import DEFAULT_BASE, manifest
    from src.identity import STORE_URL
    base = (getattr(request.app.state.settings, "public_base_url", "") or DEFAULT_BASE).rstrip("/")
    button = ('<p><a class="btn" href="desktop/windows" download>Download for Windows</a></p>' if manifest(request.app) else
              "<p><strong>The Windows app is not ready to download yet.</strong> Please check again in a few days.</p>")
    return _doc(request, "Smara for Windows", """
<p>Smara for Windows lets Smara work on your own Windows PC: open a folder, use a browser where your logins stay on that PC, sync open bills from Tally,
keep a client desk that emails your clients from your own Gmail once you approve, connect your Odoo, and talk with you out loud.
It is a <strong>beta</strong> and runs on <strong>Windows only</strong>.</p>
<h2>Easiest: the Microsoft Store</h2>
<p>No Windows warning, and the Store keeps it up to date.</p>
<p><a class="btn btn-primary" href='""" + STORE_URL + """' target="_blank" rel="noopener">Get it from the Microsoft Store</a></p>
<h2>Then sign in</h2>
<ol><li>Open Smara and press <strong>Sign in</strong>. It shows a message to send, like <code>login ABCD-EFGH</code> with your own code.</li>
<li>Press <strong>Open WhatsApp</strong> or <strong>Open Telegram</strong> and send that message to Smara, from the chat you already use with it.</li>
<li>Tap <strong>Yes</strong> when Smara asks in the chat. The app signs in by itself. There is no password, and nobody can sign in to your account without that tap in your own chat.</li></ol>
<h2>No Store on your PC? One line, no Windows warning</h2>
<p>Open <strong>PowerShell</strong> (Start menu, type PowerShell), paste this line and press Enter. It downloads the installer, checks its fingerprint and opens the normal installer.
Windows shows no blue box, because nothing was downloaded through a browser. You can <a href="desktop/install.ps1">read the script</a> first.</p>
<pre><code>irm """ + base + """/desktop/install.ps1 | iex</code></pre>
<h2>Or download the installer, and click through the warning</h2>
""" + button + """
<p>If Windows shows a blue box, click <strong>More info</strong>, then <strong>Run anyway</strong>
(the installer is not signed with a paid Windows certificate yet).</p>
<p>New to Smara? Message it on WhatsApp or Telegram first: the app signs in through that chat. Questions: <a href="mailto:""" + EMAIL + """">""" + EMAIL + """</a>.
The app checks every update against a signature built into it before installing one.</p>
<h2>What it never has</h2>
<p>The installer carries no password and no AI model key. The model key stays on Smara's server. The app asks before anything that sends,
pays, deletes or submits. See the <a href="privacy">privacy policy</a> for what is kept.</p>""")


@router.get("/privacy", response_class=HTMLResponse)
async def privacy(request: Request):
    return _doc(request, "Smara Privacy Policy", """
<div class="glance"><div style="--i:0"><b>You decide what goes out</b><span>A customer is messaged only with your approval: of that message, or of a routine that covers it.</span></div>
<div style="--i:1"><b>We do not sell your data</b><span>And we do not use it for advertising.</span></div>
<div style="--i:2"><b>You can erase it</b><span>Send "delete my data" to Smara and confirm.</span></div></div>
<p>Smara is an AI assistant that works on WhatsApp and Telegram, on your own Windows PC through Smara for Windows, and in the Smara app for Android. Anyone can use it, for work or personal tasks: business owners, professionals and other knowledge workers.
Businesses can also use it to follow up on invoices their own customers have not paid, and to keep track of what they owe. It is not a debt collection service. This page says what we keep and why.</p>
<h2>Who is responsible for what</h2>
<p>The business that uses Smara decides which customer and supplier details to share, and is responsible to its own customers for that.
Syntarus runs Smara for the business and handles that information only to provide the service.</p>
<h2>What we collect</h2>
<ul><li><strong>From the person using Smara:</strong> the name their chat app shows (Smara does not ask for a name, phone number or UPI ID; if they choose to share such details in a chat, they are kept as part of the conversation), the Telegram account they chat with Smara from (if they use Telegram), and the messages, voice notes, photos and files
they send Smara (for example an outstanding-dues sheet, a Tally export, a PDF or a bill photo), and what Smara replies.
A location is received only when the user sends it themselves: the Smara phone app reads it once, after a tap, and never in the background.</li>
<li><strong>From the Smara app, only if the owner turns it on:</strong> the open bills the business is owed and the open bills it has to pay, and the
names and phone numbers of those parties as saved in Tally. We do not copy the rest of the Tally company file, and we never receive Tally passwords.
Logins the owner uses in the Smara browser helper stay on the owner's own PC and are never sent to us.</li>
<li><strong>Sites you sign in to in Smara's own browser, only if you choose to:</strong> when a task needs you signed in to a site,
Smara either signs in with your phone number or email and asks you for the one-time code the site sends you (your reply is typed into
that site and is not kept), or sends you a one-time link that shows its browser on your phone, where you type your details yourself; Smara
does not see, store or log them. What is kept is what any browser keeps after a sign-in (that site's cookies), encrypted with a key that is
yours alone, while you keep using the site (it is dropped after 30 days unused) or until you send "sign out of" and the site's name ("sign out
everywhere" for all). "signed-in sites" lists them. Passwords, PINs and card numbers typed into the chat itself are removed before the message
is kept.</li>
<li><strong>Your Google account (Gmail, Google Calendar), only if you connect it:</strong> you sign in on Google's own page and choose
what Smara may use; Smara never sees your Google password. Smara keeps Google's access token encrypted with a key that is yours alone and uses
your Google data only to do what you ask in your chat: reading or searching your emails, writing drafts, sending an email after you tap to
approve it, and reading or adding calendar events. Email and calendar text is passed to the AI model only for that request. Smara does not
sell Google data, does not use it for advertising, does not use it to develop or train AI models, and does not let people read it, except
with your permission, for security, or where the law requires. Smara's use of information received from Google APIs adheres to the Google API
Services User Data Policy, including the Limited Use requirements. Send "disconnect google" (or remove Smara at
myaccount.google.com/permissions) and the token is revoked and deleted.</li>
<li><strong>Jobs on the owner's PC (through Smara for Windows):</strong> the words of a job given from the chat, its result, and the short description shown with
each approval pass through and are kept on our server, so the owner can answer from their chat. If a job needs a one-time code, Smara may ask the owner to
reply with it: the reply is passed to the PC, is not added to Smara's chat history, and is cleared from the request on our server once delivered. It
remains a message in the owner's own chat app. A short report the PC sends about its day (what its client desk or a routine did, or what it
needs) goes only to the owner's own chat and is kept there like Smara's other messages.</li>
<li><strong>Smara for Windows, on the owner's PC:</strong> the app's chats, its client desk (clients, leads, the messages it sent, fees), the
employees and routines the owner sets up, and its record of what it did are kept on that PC. To do a step, the app sends the AI model the
chat and what it is working with: the text of files, emails and web pages it reads, and pictures of the windows it works in. Through Smara's
own model these pass through our server, which keeps only how much was used, not the text or the pictures (the memory described next is separate). In Talk, what the owner says is
sent through our server to be turned into text, and Smara's answer to be spoken; neither the sound nor the words are kept there, only a count.
If the owner adds their own AI model or speech key instead, in the app's Settings, these go from the PC straight to the provider they chose,
under that provider's terms. A Gmail app password, an Odoo key and the access keys of other connected services are kept on the PC, encrypted by
Windows for that user, and are never sent to our server or to the AI model.</li>
<li><strong>Memory from the Smara app, on once the owner signs in to Smara for Windows:</strong> each finished Desktop chat turn is stored with the
owner's Smara memory, after secrets, card numbers, OTPs and PINs that Smara recognises are removed, so Smara can recall it later on the PC and in the
chat. The owner can turn this off in the Smara app (Settings, Memory) or by sending "stop sharing desktop memory", and have those notes erased. The Smara app's record of
what it did on the PC stays on that PC, where the owner can view and delete it.</li>
<li><strong>An anonymous install count from Smara for Windows:</strong> once a day the app sends our server a random install number
it made on that PC, the app version and whether it came from the Microsoft Store. It carries no name, account, phone number, files or chats, and
we do not keep the PC's address with it. We use it only to count how many copies are in use. Turn it off in the Smara app (Settings, Help,
Count this install). The app's update check also tells our server the installed version.</li>
<li><strong>Smara for Android:</strong> our server counts downloads of the app, visits to its download page and app openings, as numbers
per day and version, with no name, account or address. For a phone signed in to Smara, we keep the phone's model name, when it signed in
and was last used, and the app version it runs, so we can tell people with an old version to update.</li>
<li><strong>A file from the owner's PC, only when they ask for it:</strong> after a task on the PC, Smara shows the file's name and size. Only if the
owner taps Send does the file pass through our server to the owner's own chat. Our server keeps its name and size, not a copy of the file.</li>
<li><strong>About the owner's customers and suppliers:</strong> the name, phone number, bill amounts and dates the owner shares, and messages those
customers send to the shop's Smara number.</li></ul>
<h2>What we do with it</h2>
<ul><li>Answer the owner's questions, prepare statements, reports and reminders (including as PDF or Word files), and remember promises and
notes so the owner does not have to.</li>
<li>Customers and clients are messaged only with the owner's approval: of that message, or of a routine the owner approved once, which names
who it may write to and what it may say. Messages are only about their own dealings with that business, such as an unpaid invoice, a fee or a
document it needs. On WhatsApp, only those who have agreed to hear from the business are messaged, and a customer can reply STOP at any time and
will not be messaged again by that shop. Smara for Windows does not send WhatsApp messages itself: it opens them in the owner's own WhatsApp.
Its emails go from the owner's own Gmail.</li>
<li>We never move money and never store bank passwords, card numbers, UPI PINs or OTPs. Please do not send them to Smara. If you send the
password of a protected statement so Smara can open that file, your message is part of your chat history like any other.</li>
<li>When Smara looks around websites on our server, it does not sign in to your accounts there.</li>
<li>We do not use customer details for anything other than the business's own messages: no marketing, no sharing between businesses.</li></ul>
<h2>Who processes it</h2>
<p>Our server in India; an AI model provider (Sarvam), which reads message text, the text of files and photos and, for Smara for Windows, pictures
of the windows it works in, turns voice notes and Talk into text, and turns Smara's spoken answers into speech; Syntarus's own memory service, which keeps notes and promises; WhatsApp (Meta), which delivers messages and files; Telegram, which delivers messages and files when the owner
chats with Smara there; and, when you ask Smara to look something up, web search engines and the websites it opens, which receive the search words; Google, for an owner who connects their Gmail; and Microsoft, which delivers Smara for Windows through
its Store. Customers of a business are messaged on WhatsApp, or by email from the owner's own Gmail.
We do not sell data or use it for advertising.</p>
<h2>These web pages</h2>
<p>These pages set no cookies and have no ads or tracking scripts. Like most websites, our server may keep ordinary technical logs, such as your internet
address, to run and protect the service. A WhatsApp button takes you to WhatsApp, where Meta's own terms and privacy policy apply.</p>
<h2>How long</h2>
<p>Until the business leaves Smara or asks us to delete it. A file you remove from your file space can be restored for 30 days. Nightly backups on our server are kept for 7 days. Encrypted copies of them,
kept away from the server for disaster recovery, are removed after about two months.</p>
<h2>Your rights</h2>
<p>You can see your data and ask us to delete it. """ + CONTACT + """, or open the <a href="data-deletion">data deletion page</a>.
You can also write to <a href="mailto:""" + EMAIL + """">""" + EMAIL + """</a>.</p>
<h2>Security</h2>
<p>Each shop's access keys are encrypted with a key that is stored separately from the database. Shops cannot see each other's data.</p>""")


@router.get("/terms", response_class=HTMLResponse)
async def terms(request: Request):
    return _doc(request, "Smara Terms of Use", """
<p>By using Smara you agree to these terms.</p>
<h2>What Smara is</h2>
<p>An assistant that reads your business records and the files you send, answers questions, and drafts reminders, statements and reports.
It can make mistakes: check amounts before you approve anything. Smara never sends a message to your customers or clients or changes an invoice without your approval, given for that message or for a
routine you approved that covers it. With Smara for Windows it can also work in the folders and apps on your PC that you let it use. It can browse
websites on its own to find things out (opening pages and links, using menus, searching and filling in boxes), and asks you before
it takes a step meant to send, buy, pay, book, sign up or delete. It can make mistakes in telling these apart.
If you go quiet after chatting with it, Smara may send you one short follow-up about that chat within 24 hours; reply
"follow-up off" to stop these.</p>
<h2>Your responsibilities</h2>
<ul><li>Share only customer information you are allowed to share, and message customers only about their own dealings with you, such as unpaid invoices.</li>
<li>Message only customers who have given you their number or email and agreed to hear from you, and stop when they ask you to.</li>
<li>Use Smara for your own business's invoices only, not to collect debts for anyone else, and never to threaten or pressure anyone.</li>
<li>Do not use Smara to harass anyone or to send misleading messages.</li>
<li>Keep your own phone and accounts secure.</li>
<li>Check any document Smara makes before you share it. Dates and tax deadlines it shows, such as Section 43B(h) payment dates, are
estimates from the data you gave it, so confirm them with your accountant.</li></ul>
<h2>Limits</h2>
<p>Smara is provided as it is during the early access period, with daily usage limits. We may pause an account that breaks these terms.
Smara is not a financial, legal or tax adviser.</p>
<h2>Ending</h2>
<p>You can stop at any time and ask us to delete your data (see the privacy policy).</p>""")


@router.get("/data-deletion", response_class=HTMLResponse)
async def data_deletion(request: Request):
    return _doc(request, "Delete your Smara data", """
<p>You can delete everything Smara holds about you, yourself, at any time:</p>
<ol><li>Open WhatsApp (or Telegram, if you use Smara there) and message Smara: <strong>delete my data</strong>. Smara explains what will go.</li>
<li>To confirm, send exactly <strong>DELETE MY ACCOUNT</strong> (capital letters, typed). Nothing softer deletes anything.</li>
<li>Smara then deletes, right away, your shop, customers, dues, messages, files, saved skills and everything its memory service
holds about you, and tells you it is done. It cannot be undone. If the memory service cannot be reached, nothing is deleted and
Smara asks you to try again.</li>
<li>Backups made before that are removed automatically: those on our server within 7 days, and the encrypted copies kept
away from it within about two months.</li></ol>
<p>To free file space without deleting the account, send <strong>files</strong> to see your files and <strong>delete 3</strong> to remove one
(restorable for 30 days). To remove all kept files, send <strong>delete all files</strong> and confirm with <strong>DELETE ALL FILES</strong>.</p>
<p>A customer of a shop who wants their number removed can reply <strong>STOP</strong> to any message, and that shop will not message them again.</p>""")
