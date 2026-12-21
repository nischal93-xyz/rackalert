# Run RackAlert on a free server (permanent HTTPS link)

This puts RackAlert on an always-on cloud VM so friends can test it from their phones
without your computer running. You get a fixed link like `https://203.0.113.7.sslip.io`
with a real Let's Encrypt certificate. You don't need to buy a domain.

The steps below use **Oracle Cloud Always Free**. It never sleeps, which matters
because alarms and escalations must keep firing, and it is big enough for the whole
stack. Oracle asks for a card to verify your identity. Always Free resources are not
charged. The same script works on any Ubuntu VM (Google Cloud, AWS, Hetzner and so on).

What gets installed: Docker, then RackAlert's normal `docker compose` stack plus
Caddy for HTTPS (`--profile public`). Secrets are generated on the server and never
leave it. Self-signup requires an **invite code** that you choose.

---

## 1. Create the Oracle Cloud account (about 10 minutes, once)

1. Go to <https://www.oracle.com/cloud/free/> and click **Start for free**.
2. Fill in your country, name and email, then verify the email.
3. Choose a password and a **Home Region** close to you. You can't change the region later.
4. Add a card for verification. Oracle may place a small temporary hold. It does not charge you for Always Free resources.
5. Wait for the "Your account is ready" email, then sign in to the console.

## 2. Create the server (about 5 minutes)

1. Open the menu (☰) and go to **Compute → Instances**, then click **Create instance**.
2. **Name:** `rackalert`.
3. **Image and shape**, then **Change image**: pick **Canonical Ubuntu**, version **24.04** (22.04 also works).
4. **Change shape:** pick **Ampere**, then **VM.Standard.A1.Flex**. Set **2 OCPUs and 12 GB memory**. It is marked *Always Free-eligible*.
   - If you see *Out of capacity*, try another *Availability domain* at the top of the page. You can also pick **Specialty and previous generation → VM.Standard.E2.1.Micro**, which is also Always Free. It's slower to set up but it works.
5. **Networking:** keep the defaults (a new virtual cloud network with a public subnet). Make sure **Assign a public IPv4 address** is on.
6. **Add SSH keys:** choose **Generate a key pair for me** and click **Save private key**. Keep that file. You only need it for updates later.
7. Click **Show advanced options**, open the **Management** tab, and under **Initialization script** choose **Paste cloud-init script**.
8. Open [`deploy/cloud-init.sh`](../deploy/cloud-init.sh) on GitHub, click **Raw**, and copy the whole page.
9. Paste it into the box. On the line that starts with `INVITE_CODE=`, change the text inside the quotes to a code only your friends will know, for example `INVITE_CODE="pizza-ups-2026"`.
10. Click **Create**. When the instance shows **Running**, copy its **Public IP address**.

## 3. Open the web ports (about 2 minutes)

Oracle blocks web traffic until you allow it:

1. On the instance page, click the **Subnet** link (under *Primary VNIC* or the *Networking* tab).
2. Open **Security Lists** and click **Default Security List for …**.
3. Click **Add Ingress Rules** and fill in:
   - **Source CIDR:** `0.0.0.0/0`
   - **IP Protocol:** TCP
   - **Destination Port Range:** `80,443`. If the field rejects that, add two rules: one for `80` and one for `443`.
4. Click **Add Ingress Rules**.

(The script opens the matching ports inside the VM itself.)

## 4. Open it

The first boot builds everything and takes **about 10–15 minutes** (longer on the Micro shape).
Then open, on your phone or computer:

```
https://<your-public-ip>.sslip.io
```

For example `https://203.0.113.7.sslip.io`. If the page doesn't load yet, wait a few
minutes and refresh.

1. **Create your account first.** The first account becomes the admin. Use your invite code.
2. Set up 2FA in your authenticator app.
3. iPhone: tap **Share → Add to Home Screen** and open RackAlert from the home screen.
4. Go to **On-call**, tap **Enable phone push**, then **Send test alert**.

## 5. Invite friends

Send them the link and the invite code. Each friend should:

1. Open the link, tap **Create an account**, and enter the invite code.
2. Set up 2FA, add it to the home screen (iPhone), then turn on **Enable phone push**.

As the admin, add them to the escalation roster on the **On-call** page so alarm
escalations reach their phones.

---

## Later: update to the newest version

From Windows PowerShell, using the key you saved in step 2.6:

```powershell
ssh -i "$HOME\Downloads\ssh-key-2026-12-21.key" ubuntu@<your-public-ip>
```

(Use your key file's actual name.)

Then on the server:

```bash
cd /opt/rackalert && sudo git pull && sudo docker compose --profile public up -d --build
```

If Windows says the key's permissions are too open, right-click the key file and choose
**Properties → Security → Advanced**. Click **Disable inheritance** and remove everyone except your own user.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Page doesn't load after 20 minutes | Check the ingress rule (step 3). Then SSH in and run `sudo tail -50 /var/log/rackalert-setup.log`. |
| Certificate warning | Caddy retries every few minutes until ports 80 and 443 are reachable. Fix step 3 and wait. |
| "That invite code is not valid" | Codes are case-sensitive. On the server, check `grep SIGNUP /opt/rackalert/.env`. |
| Want to change the invite code | Edit `RACKALERT_SIGNUP_CODE=` in `/opt/rackalert/.env`, then run `sudo docker compose --profile public up -d`. |

## How it's set up (for the curious)

- `RACKALERT_DOMAIN=<ip>.sslip.io`: [sslip.io](https://sslip.io) resolves any `<ip>.sslip.io` name to that IP, so Caddy can get a real certificate with no DNS setup. If you own a domain, put it in `DOMAIN=` in the script (or `.env`) and point an A record at the server.
- `RACKALERT_SIGNUP_CODE`: signup needs this code. Leave it empty to allow open signup.
- `RACKALERT_TRUSTED_PROXY_HOPS=1`: Caddy sets `X-Forwarded-For`, so the rate limits and the audit log see each person's real IP.
- `RACKALERT_WEB_BIND=127.0.0.1`: the plain-HTTP web port is reachable only through Caddy.
- The data lives in Docker volumes on the VM and survives reboots and updates.
