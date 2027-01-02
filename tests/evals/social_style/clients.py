"""Two made-up clients with their own way of writing, as the exports LinkedIn and Instagram give. Nobody here is real.

    python tests/evals/social_style/clients.py <folder>      writes linkedin-export.zip, linkedin-results.csv and instagram-export.zip

Nikhil Barwe runs a made-up box factory and writes short Hinglish posts on LinkedIn: one line per paragraph, a short first line,
one box emoji at most, two hashtags, and "Bas itna hi." at the end. Ira Solanke runs a made-up home bakery and writes soft,
lower-case English captions on Instagram, with a small scene, a price line and the same sign-off.
"""
import csv
import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

END, TAGS = "Bas itna hi.", "#PackagingKiBaat #SmallFactory"
# topic | post lines (joined by blank lines) | impressions
LINKEDIN = [
    ("mistake", "Maine 400 box galat print kar diye.|Customer ka naam ulta chhapa tha.|Machine ki galti nahi thi. Proof maine check nahi kiya.|Ab har job ka proof do log dekhte hain.|Ek minute lagta hai. 400 box bachte hain. 📦", 9200),
    ("customer", "Customer ne bola, box mehenga hai.|Maine rate kam nahi kiya.|Maine poocha, pichhle mahine kitna maal toota?|Woh chup ho gaya.|Sasta box sabse mehenga hota hai.", 6100),
    ("team", "Ramkali didi aaj 9 saal ki ho gayi factory mein.|Pehle din unhone poocha tha, machine se darr nahi lagta?|Aaj woh nayi ladkiyon ko machine sikhati hain.|Training manual humne kabhi nahi banaya.|Ramkali didi hi manual hain.", 11800),
    ("mistake", "Payment terms likhe nahi the.|Order 2 lakh ka tha.|Paisa 7 mahine baad aaya.|Customer bura nahi tha. Meri chitthi adhoori thi.|Ab PO ke bina cutting shuru nahi hoti.", 8700),
    ("tip", "3 ply ya 5 ply?|Wazan 8 kilo se kam hai toh 3 ply kaafi hai.|Upar hai toh 5 ply lo.|Lambi transport hai toh bhi 5 ply.|Itna simple hai. Log phir bhi ulta karte hain. 📦", 4300),
    ("customer", "Ek achaar wali aunty aayi thi.|Order sirf 50 box ka.|Mere manager ne bola, chhota order hai sir.|Maine bola, hum bhi 50 box se shuru hue the.|Aaj woh har mahine 1200 box leti hain.", 12400),
    ("tip", "Box ka size bahar se mat napo.|Andar se napo.|Product andar jaata hai, bahar nahi.|Har hafte ek customer yeh galti karta hai.", 3900),
    ("team", "Sunday ko factory band rehti hai.|Pehle nahi rehti thi.|Ek din Imran bhai ne bola, beti mujhe uncle bolti hai.|Us din se Sunday band.|Production 6 din mein bhi poora hota hai.", 13900),
    ("money", "GST bharne ke paise alag account mein rakho.|Maine 3 saal nahi rakhe.|Har 20 tareekh ko BP badhta tha.|Ab jis din paisa aata hai, usi din GST alag.|Neend achhi aati hai.", 7200),
    ("mistake", "Naya machine liya. 6 mahine khada raha.|Operator hi nahi tha.|Maine machine pehle li, aadmi baad mein dhoonda.|Ulta karna tha.|Mehenga sabak tha.", 8900),
    ("customer", "Customer ka phone raat 11 baje aaya.|Kal subah 300 box chahiye.|Maine mana kar diya.|Subah 6 baje khud factory khol ke 120 bana diye.|Jitna bol sakte ho utna hi bolo.", 6600),
    ("tip", "Tape mat bachao.|Ek box pe 2 rupaye ka tape lagta hai.|Ek return pe 90 rupaye jaate hain.|Hisaab khud laga lo.", 4100),
    ("team", "Hamare yahan chai 11 baje hoti hai.|Sab saath peete hain. Main bhi.|Jo baat meeting mein nahi aati, chai pe aa jaati hai.|Pichhle mahine chai pe hi pata chala ki blade kharab hai.", 9900),
    ("money", "Udhaar dena business hai.|Bhool jaana business nahi hai.|Main har Shukravaar ko list kholta hoon.|Sirf 20 minute.|Pichhle saal ek bhi paisa nahi dooba.", 7800),
    ("mistake", "Maine apne sabse purane customer ko kho diya.|Wajah rate nahi tha.|Maine 2 mahine phone hi nahi kiya.|Usne socha mujhe zaroorat nahi hai.|Purane customer ko bhi phone karo.", 10300),
    ("tip", "Box pe FRAGILE likhne se kuch nahi hota.|Andar jagah khaali hai toh maal tootega.|Pehle khaali jagah bharo.|Phir sticker lagao. 📦", 4500),
    ("customer", "Online seller ne 1 star dikhaya.|Likha tha, box pichka hua aaya.|Product ekdum theek tha.|Customer pehle box dekhta hai, product baad mein.|Humne flute badla. Bas.", 5900),
    ("team", "Naya ladka tha, Devraj.|Pehle hafte mein 40 sheet kharab ki.|Maine daanta nahi. Poocha, kya samajh nahi aaya?|Scale hi galat padh raha tha.|Aaj woh sabse tez cutting karta hai.", 12100),
    ("money", "Diwali pe stock bharna tha.|Bank ne 3 hafte lagaye.|Tab samjha, loan tab maango jab zaroorat na ho.|Zaroorat ke time sab late hota hai.", 6800),
    ("mistake", "Maine bhai ko manager bana diya.|Galti uski nahi thi.|Usko sales pasand tha, maine store de diya.|6 mahine baad usne khud bola.|Ab woh sales mein hai aur khush hai.", 9500),
    ("tip", "Sample hamesha maal daal ke check karo.|Khaali box sabko achha lagta hai.|Maal daalo. Uthao. Hilao. Girao.|Phir order do.", 4000),
    ("customer", "Ek customer har baar 5 din late paisa deta tha.|Main chidhta tha.|Ek din poocha, 5 din hi kyun?|Uska apna customer 5 tareekh ko deta hai.|Maine due date badal di. Jhagda khatam.", 8300),
    ("team", "Factory mein music chalta hai.|Subah bhajan, dopahar ko purane gaane.|Ek visitor ne bola, yeh professional nahi lagta.|Hamara rejection 2 percent hai.|Gaane chalte rahenge.", 14200),
    ("money", "Rate badhana tha. Himmat nahi thi.|Kagaz 14 percent mehenga ho gaya tha.|Maine 30 customer ko khud phone kiya.|28 ne bola, theek hai.|Darr mere dimaag mein tha.", 10900),
    ("tip", "Barish mein box naram kyun hota hai?|Kagaz paani peeta hai.|Box ko zameen pe mat rakho. Palette pe rakho.|Deewar se ek haath door.|Itna kar lo, half problem gayab. 📦", 4700),
    ("mistake", "Website pe 80 hazaar kharch kiye.|Ek bhi order nahi aaya.|Phone number hi galat tha.|Teen mahine baad pata chala.|Apni hi website pe khud call karke dekho.", 9800),
    ("customer", "Mithai wale bhaiya ne 10 design maange.|Maine 2 dikhaye.|Dono unke counter pe rakh ke dikhaye.|10 minute mein final.|Zyada option dena madad nahi hai.", 6400),
    ("team", "Salary 1 tareekh ko jaati hai.|Chahe customer ka paisa aaya ho ya nahi.|11 saal mein ek baar late hui. 2 din.|Woh 2 din mujhe aaj bhi yaad hain.", 13100),
    ("money", "Sabse bada customer 60 percent business deta tha.|Mujhe garv tha.|Phir usne 2 mahine order roka.|Tab samjha, yeh garv nahi, risk tha.|Ab koi bhi 20 se upar nahi.", 9100),
    ("tip", "Box pe apna phone number chhapwao.|Ek line ka kharcha zero hai.|Box 10 haathon se guzarta hai.|Hamare 3 naye customer box dekh ke aaye.", 5200),
    ("mistake", "Maine 1 rupaye ke liye supplier badla.|Kagaz ka GSM kam nikla.|800 box wapas aaye.|Purane supplier ko phone kiya. Usne taana nahi maara.|Ab 1 rupaye ki baat nahi karta.", 9400),
    ("customer", "Customer galat tha.|Size usne hi galat diya tha. Email mein likha tha.|Maine aadha nuksaan le liya.|Woh aaj bhi hamare paas hai.|Sahi hona aur customer rakhna alag cheez hai.", 7000),
    ("team", "Lata ji ne mujhe daant diya.|Main bina helmet store mein ghus gaya tha.|Rule sabke liye hai, sir, unhone bola.|Maine helmet pehna.|Aisi team chahiye.", 15300),
    ("tip", "Die ka paisa ek baar lagta hai.|Log har order mein jod dete hain.|Supplier se poocho, die kiski hai?|Aapki hai toh wapas maango.", 4400),
    ("money", "Maine 2 saal apni salary nahi li.|Socha business bach raha hai.|Asal mein business chal hi nahi raha tha. Dikh nahi raha tha.|Apni salary likho. Tab asli profit dikhega.", 10100),
    ("mistake", "Hamne 5 tarah ke box band kar diye.|Sab bolte the, range chhoti ho jayegi.|Un 5 se saal mein sirf 9 order aate the.|Jagah khaali hui. Dimaag bhi.", 8200),
]
INSTAGRAM = [
    "the oven light is the first light on in this house.|today it was cardamom buns, and the street dog waiting by the gate.", "someone asked for a cake that looks like her grandmother's saree.|we kept the green border. we kept the tiny gold dots.",
    "rain all morning.|so we made the ginger loaf, the one that leans to the left.", "a small boy came to collect his own birthday cake.|he carried it like it was asleep.",
    "burnt the first tray.|ate it anyway, with too much butter, standing up.", "lemon week.|my hands smell like a good mood.",
    "she ordered one cupcake.|just one. said it was a hard tuesday. we put a candle in it.", "the mango man came early.|so the cake came early too.",
    "nobody tells you how quiet dough is.|it just gets on with things.", "a wedding order, and a shaking hand on the piping bag.|it held. we held.",
    "flour on the phone again.|sorry if i answered you with my elbow.", "the plum cake is soaking.|so are my socks. do not ask.",
    "my mother tasted the new brownie.|she said hmm. that is the highest award here.", "two sisters, one cake, one argument about roses.|we made half with roses.",
    "sunday trays are slower.|they come out softer, i promise it is not only me.", "a customer sent back the empty box with a drawing inside.|it is on the fridge now.",
    "first strawberries.|small, a bit sour, completely sure of themselves.", "the power went at four.|we finished the icing by the window.",
    "he wanted no writing on the cake.|then he called back. he wanted sorry on it.", "a new tin, an old recipe.|they are still getting to know each other.",
    "coffee walnut, for the people who say they do not like sweet things.|we see you at the counter.", "the cat next door has opinions about cream.|we do not discuss them.",
    "forty little jam tarts.|thirty nine. thirty eight.", "a cake for a last day at work.|she asked for it to look like a beginning.",
    "winter is when the kitchen forgives you.|everyone wants to stand near the oven.", "i dropped an egg and it did not break.|taking that as the sign for today.",
    "date and jaggery, no white sugar.|it tastes like someone remembered you.", "the smallest order this week was the kindest.|she wrote please three times.",
    "practised sugar flowers till midnight.|four good ones. one brave one.", "the bread rose before i did.|one of us has to be the responsible one.",
    "orange peel drying on the sill.|the whole room is pretending to be december.", "a little girl asked if cakes get lonely.|we now pack a cookie with each one.",
]
PRICES = ["box of six, 420", "half kilo, 650", "loaf, 280", "one kilo, 1200"]


def linkedin_text(body: str) -> str:
    return "\n\n".join([*body.split("|"), END, TAGS])


def instagram_text(number: int, body: str) -> str:
    return "\n".join([*body.split("|"), "", f"{PRICES[number % 4]}. message to order.", "from my small kitchen, ira 🌿", "", "#homebaker #smallbatch #slowbaking"])


def linkedin_zip() -> bytes:
    """LinkedIn's Shares.csv puts quotes round every line of a post; the archive also holds messages and contacts."""
    shares = io.StringIO()
    out = csv.writer(shares)
    out.writerow(["Date", "ShareLink", "ShareCommentary", "SharedUrl", "MediaUrl", "Visibility"])
    start = dt.datetime(2026, 3, 3, 3, 40)
    for n, (_, body, _) in enumerate(LINKEDIN):
        at = start + dt.timedelta(days=(n // 2) * 7 + (n % 2) * 2, minutes=n)
        out.writerow([f"{at:%Y-%m-%d %H:%M:%S}", f"https://example.com/post/{n + 1}", linkedin_text(body).replace("\n", '"\n"'), "", "", "MEMBER_NETWORK"])
    out.writerow(["2026-04-01 05:00:00", "https://example.com/post/900", "", "https://example.com/article", "", "MEMBER_NETWORK"])        # a repost with no words
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Shares.csv", shares.getvalue())
        archive.writestr("messages.csv", "FROM,CONTENT\nSomeone,PRIVATE-MESSAGE-DO-NOT-READ\n")
        archive.writestr("Connections.csv", "First Name,Email Address\nSomeone,private@example.com\n")
    return data.getvalue()


def linkedin_results() -> str:
    start, rows = dt.datetime(2026, 3, 3), ["Date,First line,Impressions,Reactions,Comments"]
    for n, (_, body, seen) in enumerate(LINKEDIN):
        at = start + dt.timedelta(days=(n // 2) * 7 + (n % 2) * 2)
        rows.append(f'{at:%Y-%m-%d},"{body.split("|")[0]}",{seen},{seen // 60},{seen // 420}')
    return "\n".join(rows) + "\n"


def instagram_zip() -> bytes:
    """Instagram's JSON writes each UTF-8 byte as its own letter; a post with several photos holds its caption once."""
    wrong = lambda text: text.encode("utf-8").decode("latin-1")
    start, posts = dt.datetime(2026, 5, 2, 6, tzinfo=dt.timezone.utc), []
    for n, body in enumerate(INSTAGRAM):
        at, caption = int((start + dt.timedelta(days=5 * n)).timestamp()), wrong(instagram_text(n, body))
        if n % 3 == 0:
            posts.append({"media": [{"uri": f"media/{n}a.jpg", "creation_timestamp": at, "title": ""}, {"uri": f"media/{n}b.jpg", "creation_timestamp": at, "title": ""}],
                          "title": caption, "creation_timestamp": at})
        else:
            posts.append({"media": [{"uri": f"media/{n}.jpg", "creation_timestamp": at, "title": caption}]})
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("your_instagram_activity/media/posts_1.json", json.dumps(posts))
        archive.writestr("your_instagram_activity/messages/inbox/someone/message_1.json", json.dumps([{"title": "PRIVATE-MESSAGE-DO-NOT-READ", "timestamp": 1}]))
    return data.getvalue()


def write(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "linkedin-export.zip").write_bytes(linkedin_zip())
    (folder / "linkedin-results.csv").write_text(linkedin_results(), encoding="utf-8")
    (folder / "instagram-export.zip").write_bytes(instagram_zip())


if __name__ == "__main__":
    write(Path(sys.argv[1]))
