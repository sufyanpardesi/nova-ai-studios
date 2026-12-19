# YOUTUBE CONNECT SETUP GUIDE (Roman Urdu)

Yeh guide batati hai ke NOVA AI Studios mein YouTube channel connect karne ke liye Google Cloud Console par OAuth credentials kaise banayein aur NOVA ko kaise configure karein.

> **Zaroori**: Koi bhi secret (Client Secret, Encryption Key) chat, report ya screenshot mein kabhi mat bhejein. Sirf apni device ki environment variables mein rakhein.

---

## 0. Pehle yeh samajh lein

- NOVA sirf **read-only** YouTube access maangta hai (`youtube.readonly` scope). Yeh channel ka naam, ID aur thumbnail padh sakta hai — upload, edit ya delete nahi kar sakta.
- NOVA aapka Google password kabhi nahi maangta aur nahi dekhta.
- Access aur refresh tokens server-side **encrypted** store hote hain.
- Jab tak credentials configure nahi hote, Connect button application mein **nazar aata hai** lekin click karne par clear configuration message milta hai. Koi fake "connected" state nahi dikhaya jata.

---

## 1. Google Cloud Console access

1. Browser mein kholen: https://console.cloud.google.com
2. Apne Google account se sign in karein (wahi account jo aap YouTube ke liye use karte hain).

## 2. Project banayein ya select karein

1. Upar ke project dropdown par click karein.
2. **New Project** par click karein, ya koi maujooda project select karein.
3. Project name dein (misal: `NOVA AI Studios`) aur **Create** par click karein.
4. Naya project banne ke baad usay select karein.

## 3. YouTube Data API v3 enable karein

1. Left menu se **APIs & Services → Library** kholen.
2. Search mein likhein: `YouTube Data API v3`
3. API par click karein aur **Enable** dabayen.

## 4. OAuth consent screen configure karein

1. **APIs & Services → OAuth consent screen** kholen.
2. User type chunein:
   - **External** (agar app sirf testing ke liye hai) ya
   - **Internal** (agar Google Workspace account hai).
3. App name likhein (misal: `NOVA AI Studios`), support email dein.
4. **Scopes** step mein **Add or remove scopes** kholen aur add karein:
   - `https://www.googleapis.com/auth/youtube.readonly`
5. **Test users** step mein apna Google account (jo YouTube channel ka owner hai) add karein.
   - **Agar app "Testing" mode mein hai to sirf in test users ko authorize kiya ja sakta hai.**
6. Save karein.

## 5. OAuth Client ID banayein

1. **APIs & Services → Credentials** kholen.
2. **Create Credentials → OAuth client ID** par click karein.
3. Application type chunein: **Web application**
4. Name dein (misal: `NOVA Local`).

## 6. Application type aur redirect URI

Yeh sab se ahem step hai. NOVA ka actual callback route:

```
/app/channels/youtube/callback
```

Local development ke liye **Authorized redirect URIs** mein exact yeh URL add karein:

```
http://127.0.0.1:4000/app/channels/youtube/callback
```

> **Note**: Agar `localhost` use karte hain to Google usay allow karta hai, lekin NOVA apni configuration mein jo exact URI ho wahi Google par registered honi chahiye. Mismatch hone par Google `redirect_uri_mismatch` error dega. Isliye dono jagah bilkul same URI rakhein.

**Cloud deployment ke liye (mustaqbil)**: Agar NOVA kisi HTTPS domain par host ho, to alag redirect URI chahiye hogi, misal:

```
https://your-domain.example/app/channels/youtube/callback
```

Google production apps ke liye HTTPS redirect URIs require karta hai. Localhost HTTP sirf local development ke liye chalega.

5. **Create** dabayen. Ab aapko **Client ID** aur **Client Secret** nazar aayenge. Secret ko safe jagah rakhein.

## 7. NOVA ko configure karein (environment variables)

Project directory mein environment variables set karein (apni shell mein ya process manager ke through):

```bash
export NOVA_YOUTUBE_CLIENT_ID="your-client-id.apps.googleusercontent.com"
export NOVA_YOUTUBE_CLIENT_SECRET="your-client-secret"
export NOVA_YOUTUBE_REDIRECT_URI="http://127.0.0.1:4000/app/channels/youtube/callback"
export NOVA_YOUTUBE_OAUTH_ENABLED=1
export NOVA_TOKEN_ENCRYPTION_KEY="<generated-key-niche-see-step-8>"
```

> `.env` file ko kabhi commit na karein. `.env.example` sirf placeholders ke liye hai.

## 8. TOKEN_ENCRYPTION_KEY generate karein

Yeh key access/refresh tokens ko encrypt karne ke liye zaroori hai. **Ek dafa** generate karein aur securely save rakhein (dobara same key ke bina purane encrypted tokens read nahi honge):

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Output ko `NOVA_TOKEN_ENCRYPTION_KEY` mein set karein. Yeh key:
- 32-byte hexadecimal (64 characters) ya urlsafe base64 form mein ho sakti hai.
- **Har startup par nayi generate mat karein** — warna purane tokens decrypt nahi honge.

## 9. NOVA restart karein

```bash
# purana server band karein (Ctrl+C ya)
pkill -f "python3 run.py"

# dobara start karein
cd /data/user/0/ai.antigem/files/home/projects/nova-ai-studios
python3 run.py
```

App start hone par: `http://127.0.0.1:4000`

## 10. Real YouTube connection test karein

1. Browser mein `http://127.0.0.1:4000` kholen aur sign in karein.
2. Sidebar se **My Channels** kholen (`/app/channels`).
3. **Connect YouTube Channel** button dabayen.
4. Google consent screen aayega — apne test user account se sign in karein aur `youtube.readonly` permission approve karein.
5. NOVA API se aapke channels laayega aur selection page dikhayega.
6. Jo channel save karna hai usay select karke **Save selected channels** dabayen.
7. My Channels page par channel ka real naam, ID aur thumbnail nazar aayega.

> **Important**: Agar Google authorization ke baad koi channel na mile, to NOVA saaf message dikhayega ("No channels were returned") aur kuch save nahi karega. Yeh isliye hota hai ke us Google account ke saath koi YouTube channel attach nahi hota.

## 11. Common OAuth errors aur unka hal

| Error | Wajah | Hal |
|-------|-------|-----|
| `redirect_uri_mismatch` | Google Console mein registered URI NOVA ke `NOVA_YOUTUBE_REDIRECT_URI` se match nahi karti | Dono jagah bilkul same URI rakhein (trailing slash bhi check karein) |
| `access_denied` | User ne consent reject kar diya | Dobara Connect dabayein aur permission approve karein |
| `invalid_client` | Client ID/Secret ghalat hai | Credentials dobara copy karein |
| `invalid_grant` | Token expire/revoke ho gaya | Channel disconnect karke dobara connect karein |
| `403 forbidden` / `quota exceeded` | YouTube API quota khatam | Thodi der baad try karein; billing enable mat karein (free-only policy) |
| Connect button par "configuration required" | Env variables missing | Upar ke steps 7–8 dobara check karein aur app restart karein |
| Token encryption error | `NOVA_TOKEN_ENCRYPTION_KEY` ghalat/missing | Wahi purani key dobara set karein jo tokens banate waqt thi |

## 12. Security reminders

- Client Secret sirf server par rakhein — browser JavaScript mein kabhi nahi.
- Tokens ko kabhi manually copy/paste na karein.
- Disconnect karne par NOVA tokens delete kar deta hai (YouTube par kuch tabdeel nahi hota).
- Agar key kho jaye to sirf reconnect se naya authorization mil sakta hai.

---

*Yeh guide NOVA AI Studios ke actual source code ke routes (`/app/channels/youtube/connect`, `/app/channels/youtube/callback`) ke mutabiq likhi gayi hai. Koi redirect path invent nahi kiya gaya.*
