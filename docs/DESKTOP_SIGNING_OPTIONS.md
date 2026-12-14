# Removing the Windows "Protected your PC" warning (SmartScreen)

Status: a comparison for the owner to decide. Nothing here is set up. Prices are from public pages read on 11 Dec 2026 and change; check each before paying.

Today the installer is not signed with a paid certificate, so Windows shows a blue box and the person must click "More info", then "Run anyway". This is the biggest remaining hurdle after the sign-in itself.

| Option | Cost (as far as checked) | Time to get | What the person sees | Notes |
|---|---|---|---|---|
| **Stay unsigned** (today) | 0 | none | Blue box; More info, Run anyway | Honest and works, but loses people. |
| **Microsoft Store listing** (what Hermes Desktop does) | Individual developer registration: Microsoft announced in Sep 2025 that it is free for individuals in many countries; some sign-up paths and regions still showed about USD 19, once. Confirm on the registration page for India. | Account verification plus Store review per release: not found in what I read; plan for days, not hours. | One-click install from the Store, no blue box. | The app must be packaged for the Store (MSIX). The in-app updater would be replaced by Store updates for those installs. Needs work in the Desktop build. |
| **Azure Artifact Signing** (formerly Trusted Signing) | Basic plan USD 9.99 per month (about USD 120 a year) for 5,000 signatures. | Identity validation by Microsoft; time and whether individuals in India qualify were **not confirmed**. Check Microsoft's eligibility page first. | Signed installer with Microsoft-backed reputation; Microsoft says it gives base reputation, so the box may still appear at first. | Cloud signing: no hardware token. Our release script would call it. |
| **OV code-signing certificate** (Sectigo, DigiCert, others) | Roughly USD 220 to 440 a year depending on seller. | Company or individual identity checks, usually days. | Signed, shows the publisher name. Reputation still builds up over downloads, so the box may appear for the first weeks. | Needs a hardware token or the seller's cloud signing. |
| **EV certificate** | Roughly USD 290 to 600 a year. | Longer checks, usually a week or more. | Since March 2024 Microsoft no longer gives EV an instant pass; same reputation build-up as OV. | Not worth the extra cost for a user-mode app. Only needed for drivers. |

## Recommendation to put to the owner
1. Try the Microsoft Store registration first: lowest cost, and it gives the Hermes-style one-click install with no warning. Cost: Desktop packaging work.
2. Keep Azure Artifact Signing as the cheaper signing option for the direct installer, once eligibility for the owner (individual or company, India) is confirmed.
3. Skip EV.

## Sources
- https://azure.microsoft.com/en-us/pricing/details/artifact-signing/
- https://blogs.windows.com/windowsdeveloper/2025/09/10/free-developer-registration-for-individual-developers-on-microsoft-store/
- https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options
- https://learn.microsoft.com/windows/apps/get-started/sign-up
