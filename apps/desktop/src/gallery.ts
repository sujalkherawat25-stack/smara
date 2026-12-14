/** Example jobs by kind of work, for the empty chat. Each one fills the message box; the owner reads it and sends it. Pure data. */
export type GalleryRole = { id: string; label: string; jobs: string[] };

export const GALLERY: GalleryRole[] = [
  { id: "shop", label: "Shop owner", jobs: [
    "Check who owes me money this month, write a polite reminder for each, and give me a one-page summary",
    "Make a poster for my Diwali offer as a PDF and a picture for WhatsApp",
    "Check my mail and tell me what needs a reply today",
    "Total this month's sales from my Tally file and make a short report" ] },
  { id: "accounts", label: "Accounts and tax", jobs: [
    "Compare my purchase register with GSTR-2B and list what does not match",
    "Make this month's GST summary as an Excel file",
    "Read the attached PDF bills and put vendor, date and amount in a sheet",
    "Check this sheet for duplicate invoices" ] },
  { id: "marketing", label: "Marketing", jobs: [
    "Make a 30-second reel for my offer, then write a caption for it in Hindi and English",
    "Write 5 Instagram captions for this week's new stock",
    "Find what three nearby shops charge for this product and tell me how my price compares",
    "Make a short PowerPoint about my shop" ] },
  { id: "office", label: "Office work", jobs: [
    "Read the attached PDF and list the key figures in simple words",
    "Make a Word report from this sheet",
    "Every morning at 9, check my mail and tell me what matters",
    "Tidy the files in this folder by type, and ask me before moving anything" ] },
  { id: "everyday", label: "Everyday", jobs: [
    "Plan a 3-day trip with a budget, a day-by-day plan and what to book first",
    "Compare these two phones and tell me which one to buy, and why",
    "Explain the attached letter to me in simple words and tell me what I need to do",
    "What can you help me with?" ] },
];

export const DEFAULT_ROLE = GALLERY[0].id;

/** The saved choice if it still exists, otherwise the first kind of work. */
export const roleOrDefault = (id: string | null | undefined) => GALLERY.some(role => role.id === id) ? String(id) : DEFAULT_ROLE;
