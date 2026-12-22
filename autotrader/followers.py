"""Opt-in public paper-feed subscribers; chat IDs never leave the server."""
import json,time
from urllib.request import Request,urlopen

class Followers:
    def __init__(self,service):
        self.s=service
        self.offset=0
        self.token=''
        self.ready=False
        self.error=''
        self.next_report={}
        with service.db:
            service.db.execute('CREATE TABLE IF NOT EXISTS subscribers (chat TEXT PRIMARY KEY, cursor INTEGER)')
            service.db.execute('CREATE TABLE IF NOT EXISTS published (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT)')

    def call(self,method,payload):
        req=Request('https://api.telegram.org/bot'+self.token+'/'+method,
                    data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        with urlopen(req,timeout=6) as r:
            data=json.load(r)
        if not data.get('ok'): raise ValueError('Telegram API error')
        return data['result']

    def record(self,body):
        self.s.db.execute('INSERT INTO published(body) VALUES (?)',(body,))
        self.s.db.execute('DELETE FROM published WHERE id < (SELECT max(id)-2000 FROM published)')

    def update(self,updates):
        s=self.s
        for u in updates:
            self.offset=max(self.offset,int(u['update_id'])+1)
            m=u.get('message',{});chat=m.get('chat',{});uid=chat.get('id',0)
            if not (chat.get('type')=='private' and uid>0 and m.get('from',{}).get('id')==uid): continue
            cmd=m.get('text','').split()
            if not cmd: continue
            cmd=cmd[0].split('@')[0]
            with s.lock,s.db:
                if cmd=='/start':
                    cursor=s.db.execute('SELECT coalesce(max(id),0) FROM published').fetchone()[0]
                    s.db.execute('INSERT OR IGNORE INTO subscribers VALUES (?,?)',(str(uid),cursor))
                    self.next_report[str(uid)]=0
                elif cmd=='/stop':
                    s.db.execute('DELETE FROM subscribers WHERE chat=?',(str(uid),))
                    self.next_report.pop(str(uid),None)

    def snapshot(self):
        s=self.s
        with s.lock:
            m=s.portfolio.summary()
            quote=('₹'+format(s.market_price,',.2f')) if s.market_price and not s.error and s.last_update and time.time()*1000-s.last_update<90000 else 'Unavailable/stale'
            return (f"BTC AutoTrader · PAPER · {s.mode}\nBTC/INR {quote} · {s.decision if s.running else 'Stopped'}\n"
                    f"Simulated equity ₹{m['equity']:,.2f} · P&L ₹{m['pnl']:+,.2f}\n"
                    "Public simulation · /stop to unsubscribe")

    def cycle(self):
        token=self.s.alerts.token
        if not token or not self.s.alerts.verified:
            self.ready=False;return
        if self.token!=token:
            self.token=token;self.offset=0
        self.update(self.call('getUpdates',{'offset':self.offset,'limit':100,'allowed_updates':['message']}))
        self.ready=True;self.error=''
        with self.s.lock:
            subs=self.s.db.execute('SELECT chat,cursor FROM subscribers ORDER BY chat').fetchall()
        for chat,cursor in subs:
            if self.s.stop_event.is_set(): break
            # Avoid duplicate updates for the explicitly configured private destination.
            if self.s.alerts.enabled and chat==self.s.alerts.chat: continue
            with self.s.lock:
                events=self.s.db.execute('SELECT id,body FROM published WHERE id>? ORDER BY id LIMIT 10',(cursor,)).fetchall()
            due=time.monotonic()>=self.next_report.get(chat,0)
            if self.s.settings.strategy=="pulse" and self.s.mode=="live" and chat in self.next_report and self.next_report[chat]>0: due=False
            if not events and not due: continue
            body='\n\n'.join([b for _,b in events]+([self.snapshot()] if due else []))
            try:
                self.call('sendMessage',{'chat_id':chat,'text':body[:4000]})
            except Exception:
                # Continue serving others, retry the failed subscriber on a later cycle.
                self.next_report[chat]=time.monotonic()+60
                continue
            with self.s.lock,self.s.db:
                if events: self.s.db.execute('UPDATE subscribers SET cursor=? WHERE chat=?',(events[-1][0],chat))
            if due:self.next_report[chat]=time.monotonic()+60
            if self.s.stop_event.wait(.05):break

    def run(self):
        while not self.s.stop_event.is_set():
            try:self.cycle()
            except Exception:self.ready=False;self.error='Telegram unavailable'
            self.s.stop_event.wait(4)
