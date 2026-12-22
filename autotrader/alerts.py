"""Telegram outbox. Database operations share the trader lock, network calls do not."""
import secrets
import time
import hashlib
import json
import os
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def message(trade, mode, strategy):
    stamp = datetime.fromtimestamp(trade['time']/1000, timezone(timedelta(hours=5, minutes=30)))
    body = (f"BTC/INR PAPER {trade['side']} · {mode} · {strategy}\n"
            f"{stamp:%d %b %Y %H:%M:%S} IST\n"
            f"{trade['qty']:.8f} BTC @ ₹{trade['price']:,.2f}\n"
            f"Fee ₹{trade['fee']:,.2f} · {trade['reason']}")
    if trade['pnl'] is not None:
        body += f"\nRealized P&L ₹{trade['pnl']:+,.2f}"
    return body


class Alerts:
    def __init__(self, service):
        self.service = service
        self.token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
        self.chat = os.getenv('TELEGRAM_CHAT_ID', '').strip()
        self.enabled = bool(self.token and self.chat.isascii() and self.chat.isdecimal() and int(self.chat)>0)
        self.code = None
        self.dest = hashlib.sha256(self.chat.encode()).hexdigest()
        self.last = 'Ready' if self.enabled else 'Private account required. Configure a bot token and positive private chat ID in Render.'
        service.db.execute('CREATE TABLE IF NOT EXISTS telegram (id INTEGER PRIMARY KEY, dest TEXT, body TEXT, attempts INTEGER DEFAULT 0)')

    def challenge(self):
        with self.service.lock:
            if self.enabled:
                raise ValueError('Already configured')
            self.code = secrets.token_hex(16)
            self.expires = time.monotonic()+600
            return dict(command='/start '+self.code, needsToken=not bool(self.token))

    def identify(self, supplied):
        with self.service.lock:
            code = self.code
        if not code:
            raise ValueError('Generate a pairing code first')
        token = self.token or str(supplied).strip()
        if not token:
            raise ValueError('Enter your dedicated bot token')
        try:
            req = Request('https://api.telegram.org/bot'+token+'/getUpdates',data=b'limit=100')
            with urlopen(req, timeout=8) as response:
                updates = json.load(response)['result']
        except Exception:
            raise ValueError('Check the token and use a dedicated bot without a webhook') from None
        for update in updates:
            msg = update.get('message', {})
            chat = msg.get('chat', {})
            uid = chat.get('id', 0)
            if (chat.get('type')=='private' and uid>0 and msg.get('from',{}).get('id')==uid
                    and msg.get('text')=='/start '+code):
                with self.service.lock:
                    if self.code!=code or time.monotonic()>self.expires:
                        raise ValueError('Generate a fresh code')
                    self.code = None
                    return dict(chatId=str(uid))
        raise ValueError('No private match. Send the exact command to your bot within 10 minutes and retry.')

    def enqueue(self, body):
        if self.enabled:
            self.service.db.execute('INSERT INTO telegram(dest,body) VALUES (?,?)', (self.dest, body))

    def status(self):
        count = self.service.db.execute('SELECT COUNT(*) FROM telegram WHERE dest=?', (self.dest,)).fetchone()[0]
        return dict(enabled=self.enabled, pending=count, last=self.last)

    def deliver(self):
        s = self.service
        with s.lock:
            row = s.db.execute('SELECT id,body,attempts FROM telegram WHERE dest=? ORDER BY id LIMIT 1', (self.dest,)).fetchone()
        if not row or not self.enabled:
            return 2
        key, body, attempts = row
        delay = min(300, 5 * 2**min(attempts, 6))
        try:
            req = Request('https://api.telegram.org/bot'+self.token+'/sendMessage',
                          data=json.dumps(dict(chat_id=self.chat, text=body)).encode(),
                          headers={'Content-Type':'application/json'})
            with urlopen(req, timeout=8) as response:
                if json.load(response).get('ok') is not True:
                    raise ValueError()
            result = 'Accepted by Telegram'
            delay = 1.2
        except HTTPError as exc:
            result = f'HTTP {exc.code}'
            if exc.code == 429:
                try:
                    delay = max(delay, int(json.load(exc)['parameters']['retry_after']))
                except Exception:
                    delay = max(delay, 60)
        except Exception:
            # Exception strings can include the token-bearing URL.
            result = 'Network or response error'
        with s.lock, s.db:
            if result == 'Accepted by Telegram':
                s.db.execute('DELETE FROM telegram WHERE id=?', (key,))
            else:
                s.db.execute('UPDATE telegram SET attempts=attempts+1 WHERE id=?', (key,))
                result += f' · retry in {delay}s'
            self.last = result
            s.log('TELEGRAM', result)
        return delay

    def run(self):
        while not self.service.stop_event.is_set():
            self.service.stop_event.wait(self.deliver())
