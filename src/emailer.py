"""Send a single HTML digest of new listings via Gmail SMTP."""

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape


_FONT = ("-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,"
         "'Helvetica Neue',sans-serif")

_SOURCE_LABEL = {
    "yad2": "יד2",
    "madlan": "מדלן",
    "fb_groups": "פייסבוק",
    "fb_marketplace": "מרקטפלייס",
}


def _score_badge(score):
    """Colored 0..100 score pill. Green >=70, amber >=55, grey below."""
    if score is None:
        return ""
    if score >= 70:
        bg, label = "#1b8a4b", "מצוין"
    elif score >= 55:
        bg, label = "#c8912a", "טוב"
    else:
        bg, label = "#8a8f98", "סביר"
    return (
        '<span style="display:inline-block;background:{bg};color:#fff;'
        'font-weight:800;font-size:15px;line-height:1;border-radius:10px;'
        'padding:7px 11px;min-width:22px;text-align:center" dir="ltr">'
        '{score:g}</span>'
        '<div style="color:{bg};font-size:10px;font-weight:700;'
        'margin-top:3px;text-align:center">{label}</div>'
    ).format(bg=bg, score=score, label=label)


def _chip(text, muted=False):
    color = "#6b7280" if muted else "#1f2937"
    bg = "#f3f4f6" if muted else "#eef2ff"
    return (
        f'<span style="display:inline-block;background:{bg};color:{color};'
        f'font-size:13px;font-weight:600;border-radius:7px;padding:3px 9px;'
        f'margin:2px 0 2px 6px">{text}</span>'
    )


def _row(l):
    price = f"₪{int(l.price):,}" if l.price else None
    rooms = f"{l.rooms:g} חדרים" if l.rooms else None
    where = escape(l.address) if l.address else None
    src = _SOURCE_LABEL.get(l.source, l.source)

    chips = ""
    if rooms:
        chips += _chip(rooms)
    if where:
        chips += _chip("📍 " + where)
    chips += _chip(src, muted=True)

    price_html = (
        f'<span style="font-size:19px;font-weight:800;color:#111" dir="ltr">'
        f'{price}</span>'
        if price
        else '<span style="font-size:14px;color:#9ca3af">מחיר בפרטי</span>'
    )

    badge = _score_badge(l.score)
    badge_cell = (
        f'<td width="62" valign="top" style="padding:0 0 0 14px">{badge}</td>'
        if badge
        else ""
    )

    if l.image:
        thumb = (
            f'<img src="{escape(l.image)}" width="128" height="96" '
            f'style="border-radius:10px;object-fit:cover;display:block" alt="">'
        )
    else:
        # Uniform placeholder so image-less posts (some FB) still look tidy.
        thumb = (
            '<div style="width:128px;height:96px;border-radius:10px;'
            'background:#eef2f7;text-align:center;line-height:96px;'
            'font-size:30px">🏠</div>'
        )
    img = (f'<td width="128" valign="top" style="padding:0 14px 0 0">'
           f'{thumb}</td>')

    title = escape(l.title or "דירה להשכרה")
    return f"""
    <tr><td style="padding:8px 0">
      <table width="100%" cellpadding="0" cellspacing="0" style="background:#fff;
        border:1px solid #e5e7eb;border-radius:14px;padding:14px">
        <tr>
          {badge_cell}
          {img}
          <td valign="top">
            <a href="{escape(l.url)}" style="font-size:16px;font-weight:700;
              color:#1d4ed8;text-decoration:none">{title}</a>
            <div style="margin:7px 0 3px">{price_html}</div>
            <div style="margin-top:6px">{chips}</div>
          </td>
        </tr>
      </table>
    </td></tr>"""


def build_html(listings):
    rows = "".join(_row(l) for l in listings)
    n = len(listings)
    noun = "דירה חדשה" if n == 1 else "דירות חדשות"
    return f"""\
    <div dir="rtl" style="background:#f4f5f7;padding:20px 0;font-family:{_FONT}">
      <div style="max-width:620px;margin:0 auto;padding:0 16px">
        <div style="font-size:22px;font-weight:800;color:#111;margin-bottom:4px">
          🏠 {n} {noun}
        </div>
        <div style="color:#6b7280;font-size:13px;margin-bottom:12px">
          מדורג לפי ציון התאמה · רמת גן
        </div>
        <table width="100%" cellpadding="0" cellspacing="0">{rows}</table>
        <div style="color:#9ca3af;font-size:12px;text-align:center;
          margin-top:18px">apartment-finder · יד2 · מדלן · פייסבוק</div>
      </div>
    </div>"""


def _recipients(to):
    """Normalize config `email_to` (string, comma-list, or YAML list) -> [addr]."""
    if isinstance(to, (list, tuple)):
        items = to
    else:
        items = str(to or "").replace(";", ",").split(",")
    seen, out = set(), []
    for addr in (a.strip() for a in items):
        if addr and addr.lower() not in seen:
            seen.add(addr.lower())
            out.append(addr)
    return out


def send(listings, to_addr):
    """Send the digest to one or more recipients. Raises on hard failures."""
    user = os.environ["GMAIL_USER"]
    pw = os.environ["GMAIL_APP_PASSWORD"]

    recipients = _recipients(to_addr)
    if not recipients:
        raise ValueError("No email recipients configured (email_to is empty).")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"🏠 {len(listings)} new apartment(s) — Ramat Gan"
    msg["From"] = user
    # One digest, all recipients on the To line (they can see each other). Use
    # Bcc instead if you'd rather they didn't — swap msg["To"] for msg["Bcc"].
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(build_html(listings), "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pw)
        s.sendmail(user, recipients, msg.as_string())
    return True
