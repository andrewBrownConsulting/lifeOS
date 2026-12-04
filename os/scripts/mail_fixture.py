import json
import mailbox
import os
import pwd
import subprocess
import sys
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

HOME = "/var/lib/mailtest"
BOX = f"{HOME}/Maildir"
USER = "/home/user"
ANDY = "Andy <andy@phone.test>"
PEOPLE = {"sam": "Sam Jones <sam.jones@phone.test>", "mum": "Mum <mum@example.org>"}
CONF = """dovecot_config_version = 2.4.0
dovecot_storage_version = 2.4.0
protocols = imap
listen = 127.0.0.1
ssl = no
auth_allow_cleartext = yes
log_path = /var/log/dovecot.log
mail_driver = maildir
mail_home = /var/lib/mailtest
mail_path = ~/Maildir
passdb static {
  password = %s
}
userdb static {
  fields {
    uid = mailtest
    gid = mailtest
    home = /var/lib/mailtest
  }
}
namespace inbox {
  inbox = yes
  separator = /
  mailbox Sent {
    special_use = \\Sent
    auto = create
  }
  mailbox Archive {
    special_use = \\Archive
    auto = create
  }
  mailbox Trash {
    special_use = \\Trash
    auto = create
  }
}
"""


def run(*command):
    return subprocess.run(command, capture_output=True, text=True)


def mail(sender, subject, text="", to=ANDY, hours=1, html="", attach=None, reply=None, mid=None):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Date"] = formatdate(time.time() - hours * 3600, localtime=True)
    message["Message-ID"] = mid or make_msgid(domain="phone.test")
    if reply:
        message["In-Reply-To"] = message["References"] = reply
    if text:
        message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html") if text else message.set_content(html, subtype="html")
    if attach:
        message.add_attachment(attach[1], maintype="application", subtype="pdf", filename=attach[0])
    return message


def put(folder, message, read=False):
    box = mailbox.Maildir(BOX, create=True)
    target = box if folder == "INBOX" else box.get_folder(folder) if folder in box.list_folders() else box.add_folder(folder)
    item = mailbox.MaildirMessage(message)
    if read:
        item.set_subdir("cur")
        item.set_flags("S")
    target.add(item)


def owner():
    run("chown", "-R", "mailtest:mailtest", HOME)


def password(word):
    with open("/etc/dovecot/dovecot.conf", "w") as f:
        f.write(CONF % word)
    print(run("doveconf", "-n").stderr.strip())
    subprocess.run(["rc-service", "dovecot", "restart"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def smtp(on):
    running = run("pgrep", "-f", "aiosmtpd").returncode == 0
    if on and not running:
        subprocess.Popen(["su", "mailtest", "-s", "/bin/sh", "-c", f"exec python3 -m aiosmtpd -n -l 127.0.0.1:2525 -c aiosmtpd.handlers.Mailbox {BOX} >{HOME}/smtp.log 2>&1"],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
    elif not on:
        run("pkill", "-f", "aiosmtpd")
    print("smtp", "on" if on else "off")


def account():
    path = f"{USER}/.config/phoneos/mail.json"
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"email": "andy@phone.test", "name": "Andy", "password": "test", "imap": "127.0.0.1", "imap_port": 143, "imap_tls": "none",
                   "smtp": "127.0.0.1", "smtp_port": 2525, "smtp_tls": "none", "sent": "Sent", "archive": "Archive", "trash": "Trash", "copy_sent": True}, f)
    user = pwd.getpwnam("user")
    os.chmod(path, 0o600)
    os.chown(path, user.pw_uid, user.pw_gid)
    os.chown(os.path.dirname(path), user.pw_uid, user.pw_gid)
    print("wrote", path)


def seed():
    if os.path.exists(f"{HOME}/seeded"):
        return print("already seeded")
    lunch = make_msgid(domain="example.org")
    andy = make_msgid(domain="phone.test")
    pixel = '<img src="http://203.0.113.9/pixel.gif?u=andy" width="1" height="1">'
    table = "<table><tr><th>Event</th><th>When</th></tr><tr><td>Winter fair</td><td>Sat 13 Dec</td></tr><tr><td>Carol concert</td><td>Fri 19 Dec</td></tr></table>"
    long = "\n".join(f"Line {i} of the minutes: the committee agreed item {i}." for i in range(1, 181))
    quoted = "\n".join(f"> earlier point {i} from the last email" for i in range(1, 15))
    for i in range(40):
        put("INBOX", mail(f"Club {i} <club{i}@example.net>", f"Weekly notes {i}", f"Notes number {i}.", hours=72 + i * 20), True)
    put("INBOX", mail("Old Friend <friend@example.net>", "Long time no see", "How have you been?", hours=21 * 24), True)
    put("INBOX", mail("Committee <committee@example.net>", "Minutes and actions", f"Hi Andy,\n\n{long}\n\nOn Tue, Sam wrote:\n{quoted}\n\n-- \nThe Committee\nexample.net", hours=30), True)
    put("INBOX", mail("Fastmail <billing@fastmail.example>", "Your invoice for December", "Your invoice is attached.\n\nThanks,\nFastmail", hours=26, attach=("invoice.pdf", b"%PDF-1.4 " + b"0" * 120000)), True)
    put("INBOX", mail("Lou <lou@example.net>", "Café plans ☕", "Coffee at the new place on Saturday?", hours=8), True)
    put("INBOX", mail("Mum <mum@example.org>", "Sunday lunch", "Lunch at ours on Sunday, 1 o'clock. Who's coming?", hours=6, mid=lunch), True)
    put("Sent", mail(ANDY, "Re: Sunday lunch", "Count me in, I'll bring pudding.", to="Mum <mum@example.org>", hours=5, reply=lunch, mid=andy), True)
    put("INBOX", mail("Mum <mum@example.org>", "Re: Sunday lunch", "Lovely. Roast chicken unless anyone objects.", hours=4, reply=andy))
    put("INBOX", mail("Town News <news@town.example>", "This week in town", html=f"<html><body><h1>This week</h1><p>Dates for your diary:</p>{table}<p>See you there!</p>{pixel}</body></html>", hours=3))
    put("INBOX", mail(PEOPLE["sam"], "Friday's report", "Hi Andy,\n\nThe report is nearly done. Can you check the figures on page 3 before Friday?\n\nThanks,\nSam", hours=1))
    open(f"{HOME}/seeded", "w").close()
    print("seeded")


def main(args):
    if "vphone.name=" not in open("/proc/cmdline").read():
        sys.exit("mail_fixture runs only in the vm")
    if args[:1] == ["say"]:
        put("INBOX", mail(PEOPLE[args[1]], " ".join(args[2:])[:40], " ".join(args[2:]), hours=0))
        return owner()
    if args[:1] in (["break"], ["fix"]):
        return password("broken" if args[0] == "break" else "test")
    if args[:1] == ["smtp"]:
        return smtp(args[1] == "on")
    if args[:1] == ["ls"]:
        box = mailbox.Maildir(BOX)
        for message in (box if args[1] == "INBOX" else box.get_folder(args[1])):
            print(message["Date"], "|", message["From"], "|", message["Subject"], "|", message["In-Reply-To"] or "")
        return
    if run("which", "dovecot").returncode:
        print(run("apk", "add", "-q", "dovecot", "py3-aiosmtpd").stderr)
    if run("id", "mailtest").returncode:
        run("adduser", "-D", "-h", HOME, "-s", "/sbin/nologin", "mailtest")
    seed()
    owner()
    password("test")
    smtp(True)
    account()


main(sys.argv[1:])
