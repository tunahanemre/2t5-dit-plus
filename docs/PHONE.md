# Use DIT+ from your iPhone

Watch your offloads from your phone and, once you pair it, control them. No App Store and no account: just an icon on your Home Screen.

> Screenshots marked `[SHOT: ...]` are placeholders until the final pictures are taken.

## What your phone can do

**Watch.** Progress, speed, time left and time elapsed of the running offload. Warnings as they happen (a drive filling up, a card pulled, a failed copy). When a job ends you see the verdict, and if something is wrong: **Not safe to clear this card yet**, with the reason.

**Control (after you pair the phone once).** The buttons are:

| Button | What it does |
|---|---|
| **Start offload** | Starts the copy for a card DIT+ already recognizes. |
| **Stop** / **Restart** | Stops a running job at a safe point, and restarts it. Files already copied are kept; only unfinished files are redone. |
| **Cancel job** | Cancels a job that has not copied anything yet (for example the wrong card). A job that has copied files cannot be cancelled. Use Stop. |
| **Retry** | Tries a failed step again (for example the MHL check). It writes nothing to the card. |
| **Remove from list** | Takes a stale job off the phone's list. This removes the list entry only. Your footage, copies and reports are never touched. |
| **Start over** | For a stopped or failed job: begins a new job from the same card into a new folder. The old attempt stays as it is. Off until you allow it on the Mac. |
| **Eject** | Powers down a drive so someone can pick it up, only when it is safe. |

`[SHOT: the Live screen on an iPhone: progress, speed, time left, elapsed]`

## Set it up on the same Wi-Fi

Your phone and your Mac must be on the same Wi-Fi network. Nothing is reachable from the internet.

1. On the Mac, open DIT+ and go to **Setup**, then **Phone**.
2. Switch on **Phone on this network (no internet needed)**. It is off until you turn it on, so nobody can reach DIT+ by accident.
3. Under the switches the Mac shows an address such as `http://<your Mac's name>.local:2560/m/` (an IP address is shown as a fallback) with a QR code.
4. On the iPhone, point the Camera at the QR code, or type the address into Safari. You can already watch.
5. In Safari tap **Share**, then **Add to Home Screen**. The icon is called **2T5 DIT+ LAN**. Open it.
6. To control as well, pair the phone (next section).

`[SHOT: the Mac's Setup, Phone screen with the switches, the address and the QR code]`
`[SHOT: Safari Share sheet with "Add to Home Screen"]`

## Pair the phone (once per icon)

1. On the Mac, in **Setup**, **Phone**, click **Pair a phone**. The Mac shows a code like `ABCD-EFGH` (8 characters). It works once and expires after 5 minutes. **Cancel** closes it sooner.
2. On the phone, open the icon, then **More**, then **This phone**, then **Pair this phone**, and type the code.
3. If the code expires, click **Pair a phone** again for a new one.

Each Home Screen icon is paired on its own. If you use both icons, pair both.

`[SHOT: the pairing code on the Mac] [SHOT: the phone's More, This phone, Pair this phone]`

## Use it from anywhere (Tailscale)

Tailscale is a free service that links your own devices together over the internet, privately, as if they were on one network. Only devices signed in to your account can see each other.

1. Install Tailscale on the Mac and on the iPhone: <https://tailscale.com/download>.
2. Open Tailscale on both and sign in with the **same account**.
3. On the Mac, in **Setup**, **Phone**, the **Tailscale** address appears (`http://<tailnet-ip>:2560/m/`) with a QR code. It is shown when Tailscale is running.
4. On the iPhone, scan it or type it into Safari, then **Share**, **Add to Home Screen**. The icon is called **2T5 DIT+**.
5. Pair the phone as above.

Both the Mac and the phone need internet for this. Over Tailscale a desktop browser on another device must pair too: only paired devices can control.

## No Wi-Fi on set? Use your phone's hotspot

1. On the iPhone: Settings, **Personal Hotspot**, switch on **Allow Others to Join**.
2. Join the Mac to the iPhone's network.
3. Follow the same-Wi-Fi steps above.

Keep the phone awake and nearby: a hotspot uses battery and sleeps with the screen off. **TODO: still being tested with no cell signal at all.**

## Two Macs

If you run DIT+ on two Macs, the **Control both Macs** panel at the bottom of **Setup**, **Phone** sets it up. On the phone, the Live tab shows both, labeled **This Mac** and the other Mac's name. A Mac that is away shows **away** and has no controls.

## Settings on the Mac, and unpairing

In **Setup**, **Phone**:

- **Allow paired phones to act (Remote actions).** On: paired phones can use the buttons above. Off: every phone can only watch.
- **Phone on this network (no internet needed).** Off by default. Switching it off closes that access right away.
- **Allow Start over from the phone.** Off by default.
- **A stopped or failed job may be taken off the phone's list after N hours without activity.** Default 6 hours; you can set 1 to 720.
- **Paired phones** table: click **Forget** next to a phone to unpair it at once. On the phone itself: **More**, **Forget this phone**. A forgotten phone can watch, but cannot control until it pairs again.
- **Jobs removed from the list:** bring any job back here on the Mac at any time. On the phone you can undo within 5 minutes.

`[SHOT: the Mac's Setup, Phone screen: the switches and the paired-phones table]`

## When the connection drops

If the phone loses the Mac it shows **Live link lost. Reconnecting...** and the numbers dim. Buttons switch off. Numbers older than 90 seconds show a dash, never an old number that looks current.

Your offload is not affected: the phone only watches and sends commands, the Mac does the copying. When the link returns, the phone catches up by itself.

Without internet, alerts do not reach your lock screen. The Mac still shows its own notification, and the phone shows alerts while the app is open. Telegram messages, if you use them, are held and sent when internet returns.

## Safety

- **Nothing is ever formatted or erased from the phone.** DIT+ has no delete or format command, on the phone or anywhere else.
- **Remove from list** removes the list entry only.
- **Eject** first shows **Safe to eject** or **Not safe yet: the reason**. It works only when nothing is reading or writing the drive, every copy on it is verified and no job still needs it. After it succeeds you see **the drive name: Safe to unplug.**
- Signing a card as cleared is done on the Mac only, never from the phone.
- Every confirmation names what it will touch, and **Cancel** is the highlighted choice.

## Troubleshooting

**The phone cannot reach the Mac.**
Check both are on the same Wi-Fi (or both signed in to Tailscale and online). For the same-Wi-Fi icon, check **Phone on this network** is on. Try the address with the number instead of the `.local` name. Hotel and venue Wi-Fi often blocks devices from talking to each other: use the hotspot.

**The pairing code does not work.**
Codes work once and expire after 5 minutes. Click **Pair a phone** on the Mac for a new one and type it right away.

**I can watch but there are no buttons.**
The phone is not paired (More, This phone, Pair this phone), or **Allow paired phones to act (Remote actions)** is off on the Mac, or the link is lost. Each button says why it is off.

**Eject says "Not safe yet".**
Read the reason. Usually a copy is still running or one copy is not verified yet. Wait or fix it, then try again.

**Start over is missing.**
It is off until you switch on **Allow Start over from the phone** on the Mac.

**The icon shows nothing after I changed networks.**
Each way in (same Wi-Fi, Tailscale) is its own icon with its own address. Open the one that matches where you are.

**I lost my phone.**
On the Mac, **Forget** it in the paired-phones table.

---

### Open TODOs (remove before publishing)

1. Hotspot with no cell signal: pending the on-set test.
2. Real screenshots to replace every `[SHOT: ...]`.
