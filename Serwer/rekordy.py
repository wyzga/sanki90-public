#!/usr/bin/env python3
"""Rekordy gry Sanki '90: małe API z bazą SQLite. Wystarczy sam Python 3.8+, bez dodatkowych pakietów.

  rekordy.py serwer [--port 8790] [--gra plik.html]   uruchamia API (z --gra podaje też grę, do prób na własnym komputerze)
  rekordy.py lista [ile]                              najlepsze wyniki
  rekordy.py usun NICK                                usuwa wpis gracza
  rekordy.py kopia PLIK                               kopia zapasowa bazy, można robić w trakcie działania

Baza leży w katalogu ze zmiennej REKORDY_DANE (domyślnie /var/lib/sanki90-rekordy).
"""
import argparse, base64, functools, hashlib, ipaddress, json, math, os, re, sqlite3, struct, sys, threading, time, unicodedata, urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue

ILE = 20                                   # tyle miejsc widać w grze
# Dystans to linia prosta od startu. Najlepsze z ponad 700 prawdziwych zjazdów miały 83 m i 32,4 km/h, a limity dają zapas.
# MAX_STYL to styl bez premii za brzuch (20% punktów), którą doliczamy, gdy trasa pokazuje zjazd na brzuchu albo gdy trasy nie ma.
MAX_M, MAX_KMH, MAX_STYL = 95.0, 36.0, 1200
PROBEK, KROK_T = 300, .2                   # trasa ducha: najwyżej minuta, 5 próbek na sekundę
# Tego gra nie nagra: zjazdy trwają do 21 s, a z dala od górki rozpędzisz się biegiem albo odpychaniem do około 21 km/h.
MAX_CZAS, SZCZYT, OD_SZCZYTU, BEZ_GORKI_KMH = 35.0, (19.1, 12.0), 25.0, 24.0
DUCH_OD = 250                              # od tylu punktów szukamy rywala komuś, kto nie ma jeszcze wyniku
NA_MINUTE, NOWYCH_NA_GODZINE = 30, 20      # limity z jednego adresu; adresy są tylko w pamięci, nie w bazie
# Brzydkie słowa. Nick porównujemy po uproszczeniu (patrz odczyty): bez ogonków, ch = h, ó = u, więc wzorce też tak są zapisane.
# WSZEDZIE szuka w całym nicku, także pisanym z odstępami. SLOWA szuka tylko w obrębie jednego słowa, bo te litery trafiają się też w zwykłych nickach.
WSZEDZIE = re.compile('|'.join((
    r'kurw|kuaw[ay]|kurew(?!icz)|kurf[ay]|huj(?!ac|nack|n[ay]$)|pierdo[lk]|pierdal|pierdziel|pizd|jeban|jebac|jebal|jebi[esa]|jebn|jeblo|[aoy]jeb|(?:roz|prze|od|z|w)jeb',
    r'skurw|sukinsyn|sukinkot|cwel|kutas|dziwk|sperm(?!ut)|pedal(?!ow|uj)|pedryl|pedofil|burdel|hwdp|hitler|siegheil|aushwitz|auszwic|holo[ck]aust',
    r'fuck|cunt(?!horpe)|(?<!ta)(?<!tab)bith|whore|pussy(?!cat|foot)|ass?hole|nigg|nigger|faggot|dildo|blowjob|blya[td]|pidor')))
SLOWA = re.compile('|'.join((
    r'\bjeb(?:y|c|ka|)\b|\bdup(?:a|y|e|o|na|ie|ek|ka|ki|ia|cia|sk\w*|eczk\w*)\b|dupa\b|\bcip(?:a|y|e|o|ka|ki|ke|ko|cia|sk\w*)\b|\bg[ou]w(?:n[aoi](?!r)|ien)',
    r'\b(?:za|na|ob|po|wy|ze|o|u|)sra(?:j|c|l|la|ly|ka|ki|m|sz|ny|na|nie|czk\w*)\b|\bsuk[aoe]\b|\bfiut|\bciot[aoy]\b|\b(?:wy|)ruha(?:c|cz|nie|m|sz|j|l)\b',
    r'\bcyc(?:ki|e|uszki|ek)\b|\bszmat[ay]\b|\bdebil(?!it)|\bidiot|\bkretyn|\bczarnuh|\bc?holera\b|\b[sw]?pierd|\bgwal(?:t(?!ow)|c)|\bpedo\b|\bnazi(?:sta|s|)\b|\bheil\b|\bkkk\b',
    r'\bshit(?:y|s|ty|head|)\b|bullshit|\bdick(?:s|head|)\b|\bcocks?(?:ucker|)\b|\bpenis|\bporn(?!es)|\bsex(?:y|i|o|)\b|\bseks|\bslut(?:s|)\b|\brap(?:e|ist)\b|\banal\b|\banus\b|\bass\b',
    r'\bwank(?:er|)\b|\btit(?:s|ties)\b|\bnigg?a\b|\bvagina|\bwagina|\bboobs?\b|\bhu[yi]\b|\bhoj\b|\beba(?:t|l|ny)\b|\bfick(?!le)|\bfotze|\barsh|\bsheis')))
WYGLAD = str.maketrans('авекмнорстухіјѕзьαβεικνορτυχωμη', 'abekmhopctyxijszbabeikvoptuxwun')      # cyrylica i greka, które udają łacińskie litery
BRZMIENIE = str.maketrans({**dict(zip('абвгдезийклмнопрстуфхыіїєґэц', 'abwgdeziiklmnoprstufhyiiegec')), 'й': 'j', 'ё': 'e', 'ж': 'z', 'ч': 'cz', 'ш': 'sz', 'щ': 'sz', 'ъ': '', 'ь': '', 'ю': 'yu', 'я': 'ya'})
LACINSKA = re.compile(r'LATIN (?:SMALL |CAPITAL )?LETTER (?:SMALL CAPITAL |SMALL |CAPITAL |TURNED |REVERSED |OPEN |SCRIPT |DOTLESS )*([A-Z])(?: WITH .*)?$')


def prosta(c):
    """Litera bez ozdobników. Znaki takie jak ł, ø albo małe kapitaliki nie mają rozkładu w Unicode, dlatego rozpoznajemy je po nazwie."""
    if c == 'ó':
        return 'u'
    c = unicodedata.normalize('NFKD', c)[0]
    x = c >= '\x80' and LACINSKA.match(unicodedata.name(c, ''))
    return x.group(1).lower() if x else c


def odczyty(nick):
    """Nick na wszystkie sposoby, na jakie można go przeczytać: cyfry zamiast liter, v jako w albo u, q jako k albo ku, cyrylica z wyglądu albo z brzmienia."""
    for n in {nick, ''.join(' ' + c if c.isupper() and p.islower() else c for p, c in zip(' ' + nick, nick))}:
        n = n.lower()
        for cyr in (WYGLAD, BRZMIENIE) if any(c >= 'Ͱ' for c in n) else (WYGLAD,):
            t = ''.join(map(prosta, n.translate(cyr)))
            for cyfry in ('oizeasgtbg', 'olzeasgtbg', ' ' * 10) if re.search(r'\d', t) else ('0123456789',):
                a = re.sub(r'[\W\d_]+', ' ', t.translate(str.maketrans('0123456789', cyfry))).replace('ch', 'h')
                for v in 'wu' if 'v' in a else 'w':
                    for q in ('k', 'ku') if 'q' in a else ('k',):
                        yield a.replace('v', v).replace('q', q).strip()


@functools.lru_cache(4096)
def brzydki(nick):
    for a in odczyty(nick):
        for t in {a, re.sub(r'([^\W ])\1+', r'\1', a)}:
            razem = t.replace(' ', '')
            if WSZEDZIE.search(razem) or SLOWA.search(t) or (max(map(len, t.split()), default=0) < 3 and SLOWA.search(razem)):
                return True
    return bool(re.search(r'14\W?88', nick))


class Blad(Exception):
    def __init__(self, kod, powod, szczegol=None):
        super().__init__(powod)
        self.kod, self.powod, self.szczegol = kod, powod, szczegol   # szczegół trafia tylko do dziennika serwera


def czysty_nick(v):
    if not isinstance(v, str):
        raise Blad(400, 'nick')
    n = ' '.join(unicodedata.normalize('NFKC', v).split())
    if not 2 <= len(n) <= 16 or not all(c.isalnum() or c in " _-.'’" for c in n) or not any(c.isalnum() for c in n):
        raise Blad(400, 'nick')
    if brzydki(n):
        raise Blad(400, 'brzydki')
    return n


def klucz_nicku(n):
    """Nicki różniące się tylko wielkością liter, odstępami lub znakami to ten sam nick."""
    return ''.join(c for c in n.casefold() if c.isalnum())


def liczba(v, mx):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= mx:
        raise Blad(400, 'wynik')
    return v


def trasa_z(t, m, k):
    """Trasa zjazdu dla ducha (zapisuje ją Gra/src/duchy.js) albo None, gdy jej brakuje lub nie zgadza się z wynikiem."""
    return ocen_trase(t, m, k)[0]


def ocen_trase(t, m, k):
    """(trasa, na brzuchu, powód braku). Trasę, której gra nie mogła nagrać, odrzuca razem z wynikiem (Blad).

    7 bajtów: 1 = na brzuchu, start x i z w cm, kurs w 1/10000 rad. Potem po 4 bajty na próbkę: dx i dz co 2 cm, wysokość lotu co 2 cm, skręt co 1/128 rad.
    """
    if t is None:
        return None, None, 'brak trasy'
    if not isinstance(t, str) or len(t) > 4 * (7 + 4 * PROBEK) / 3 + 4 or not re.fullmatch(r'[A-Za-z0-9+/]+={0,2}', t):
        return None, None, 'zly zapis'
    try:
        b = base64.b64decode(t, validate=True)
    except ValueError:
        return None, None, 'zly zapis'
    if len(b) < 15 or (len(b) - 7) % 4 or b[0] > 1:
        return None, None, 'zly zapis'
    kroki = [struct.unpack_from('<bbBb', b, i)[:2] for i in range(7, len(b), 4)]
    x0, z0 = (q / 100 for q in struct.unpack_from('<hh', b, 1))
    if len(kroki) * KROK_T > MAX_CZAS:
        raise Blad(400, 'wynik', f'zjazd trwa {len(kroki) * KROK_T:.0f} s')
    if k > BEZ_GORKI_KMH and math.hypot(x0 - SZCZYT[0], z0 - SZCZYT[1]) > OD_SZCZYTU:
        raise Blad(400, 'wynik', f'start {math.hypot(x0 - SZCZYT[0], z0 - SZCZYT[1]):.0f} m od górki')
    x, z = (sum(q[i] for q in kroki) * .02 for i in (0, 1))
    v = max(math.hypot(*q) for q in kroki) * .02 / KROK_T
    if abs(math.hypot(x, z) - m) > .8:
        return None, b[0], f'trasa ma {math.hypot(x, z):.1f} m'
    if v > k / 3.6 * 1.05 + .4 or v < k / 3.6 * .7 - .6 or max(abs(x0), abs(z0)) > 200:
        return None, b[0], f'na trasie {v * 3.6:.1f} km/h'
    return base64.b64encode(b).decode(), b[0], None


class Baza:
    def __init__(self, plik):
        self.zamek = threading.Lock()
        self.b = sqlite3.connect(plik, check_same_thread=False, timeout=10, isolation_level=None)
        self.b.execute('CREATE TABLE IF NOT EXISTS gracze(id TEXT PRIMARY KEY, nick TEXT NOT NULL, klucz TEXT NOT NULL UNIQUE,'
                       ' p INTEGER NOT NULL, m REAL NOT NULL, k REAL NOT NULL, s INTEGER NOT NULL, kiedy INTEGER NOT NULL)')
        # trasa najlepszego zjazdu gracza, odkąd gra je nagrywa; jej wynik (p) bywa niższy niż rekord z tabeli gracze
        self.b.execute('CREATE TABLE IF NOT EXISTS trasy(id TEXT PRIMARY KEY, p INTEGER NOT NULL, trasa TEXT NOT NULL)')
        self.b.execute('CREATE INDEX IF NOT EXISTS wg_punktow ON gracze(p DESC, kiedy)')

    def lista(self, id_=None, ile=ILE):
        """Najlepsze wyniki; id_ wskazuje gracza, który pyta (sam skrót, nigdy nie wraca w odpowiedzi)."""
        with self.zamek:
            w = self.b.execute('SELECT id, nick, p, m, k, s, id IN (SELECT id FROM trasy) FROM gracze ORDER BY p DESC, kiedy, id LIMIT ?', (ile,)).fetchall()
            o = {'lista': [{'n': r[1], 'p': r[2], 'm': round(r[3], 1), 'k': round(r[4]), 's': r[5], **({'ja': 1} if r[0] == id_ else {}), **({'d': 1} if r[6] else {})} for r in w],
                 'ile': self.b.execute('SELECT COUNT(*) FROM gracze').fetchone()[0]}
            ja = self.b.execute('SELECT nick, p, m, k, s, kiedy, id FROM gracze WHERE id = ?', (id_,)).fetchone() if id_ else None
            if ja:
                n = self.b.execute('SELECT COUNT(*) FROM gracze WHERE p > :p OR (p = :p AND (kiedy < :t OR (kiedy = :t AND id < :id)))', {'p': ja[1], 't': ja[5], 'id': ja[6]}).fetchone()[0]
                o['ja'] = {'n': ja[0], 'p': ja[1], 'm': round(ja[2], 1), 'k': round(ja[3]), 's': ja[4], 'miejsce': n + 1}
            return o

    def dla_graczy(self, id_=None):
        """To samo co lista, ale brzydki nick sprzed zaostrzenia filtra zastępuje słowo „Gracz”. Wynik zostaje."""
        o = self.lista(id_)
        for r in o['lista'] + [o.get('ja')] * ('ja' in o):
            if brzydki(r['n']):
                r['n'] = 'Gracz'
        return o

    def duchy(self, id_=None, kto=None):
        """Trasy do ścigania się: najlepsze, te tuż nad pytającym i ta wybrana po nicku. Od najlepszej."""
        q = 'SELECT t.id, g.nick, t.p, t.trasa FROM trasy t JOIN gracze g ON g.id = t.id'
        with self.zamek:
            ja = self.b.execute('SELECT COALESCE((SELECT p FROM trasy WHERE id = ?), (SELECT p FROM gracze WHERE id = ?))', (id_, id_)).fetchone()[0]
            w = self.b.execute(q + ' ORDER BY t.p DESC, t.id LIMIT 6').fetchall()
            w += self.b.execute(q + ' WHERE t.p > ? ORDER BY t.p, t.id LIMIT 12', (max(DUCH_OD, ja or 0),)).fetchall()
            if kto:
                w += self.b.execute(q + ' WHERE g.klucz = ?', (klucz_nicku(kto),)).fetchall()
        return {'duchy': [{'n': 'Gracz' if brzydki(n) else n, 'p': p, 't': t} for i, n, p, t in sorted(set(w), key=lambda r: (-r[2], r[0])) if i != id_]}

    def zapisz(self, id_, nick, wynik, nowy_wolno, trasa=None):
        """Zapisuje nick i, jeśli jest lepszy, wynik. Bez wyniku tylko sprawdza albo zmienia nick."""
        kl = klucz_nicku(nick)
        with self.zamek:
            if self.b.execute('SELECT 1 FROM gracze WHERE klucz = ? AND id <> ?', (kl, id_)).fetchone():
                raise Blad(409, 'zajety')
            jest = self.b.execute('SELECT p FROM gracze WHERE id = ?', (id_,)).fetchone()
            if jest:
                self.b.execute('UPDATE gracze SET nick = ?, klucz = ? WHERE id = ?', (nick, kl, id_))
                if wynik and wynik[0] > jest[0]:
                    self.b.execute('UPDATE gracze SET p = ?, m = ?, k = ?, s = ?, kiedy = ? WHERE id = ?', (*wynik, int(time.time()), id_))
            elif wynik:
                if not nowy_wolno():
                    raise Blad(429, 'za-czesto')
                self.b.execute('INSERT INTO gracze VALUES(?, ?, ?, ?, ?, ?, ?, ?)', (id_, nick, kl, *wynik, int(time.time())))
            if wynik and trasa:
                self.b.execute('INSERT INTO trasy VALUES(?, ?, ?) ON CONFLICT(id) DO UPDATE SET p = excluded.p, trasa = excluded.trasa WHERE excluded.p > trasy.p', (id_, wynik[0], trasa))

    def usun(self, nick):
        with self.zamek:
            self.b.execute('DELETE FROM trasy WHERE id IN (SELECT id FROM gracze WHERE klucz = ?)', (klucz_nicku(nick),))
            return self.b.execute('DELETE FROM gracze WHERE klucz = ?', (klucz_nicku(nick),)).rowcount


class Limit:
    def __init__(self, ile, okno):
        self.ile, self.okno, self.kto, self.zamek = ile, okno, {}, threading.Lock()

    def wolno(self, kto):
        t = time.monotonic()
        with self.zamek:
            if len(self.kto) > 5000:
                self.kto = {a: q for a, q in self.kto.items() if q and t - q[-1] < self.okno}
            q = self.kto.setdefault(kto, deque())
            while q and t - q[0] >= self.okno:
                q.popleft()
            if len(q) >= self.ile:
                return False
            q.append(t)
            return True


def skrot(v):
    if not isinstance(v, str) or not re.fullmatch(r'[0-9a-f]{32}', v):
        raise Blad(400, 'id')
    return hashlib.sha256(v.encode()).hexdigest()


def wynik_z(d):
    if 'm' not in d:
        return None
    m, k, s = liczba(d['m'], MAX_M), liczba(d.get('k'), MAX_KMH), d.get('s')
    p = math.floor(m * k + .5)             # tak samo liczy gra: Math.round(metry * km/h)
    if isinstance(s, bool) or not isinstance(s, int) or s % 10 or not 0 <= s <= MAX_STYL + p * .2 + 10:
        raise Blad(400, 'wynik')
    if p + s <= 0:
        raise Blad(400, 'wynik')
    return p + s, m, k, s


def obsluga(baza, gra=None):
    zapisy, nowi = Limit(NA_MINUTE, 60), Limit(NOWYCH_NA_GODZINE, 3600)

    class O(BaseHTTPRequestHandler):
        server_version, sys_version, timeout = 'rekordy', '', 15

        def skad(self):
            a = self.headers.get('X-Real-IP') or self.client_address[0]
            try:
                ip = ipaddress.ip_address(a)
                return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)
            except ValueError:
                return a[:64]

        def daj(self, kod, d):
            b = json.dumps(d, ensure_ascii=False).encode()
            self.send_response(kod)
            for a, v in (('Content-Type', 'application/json; charset=utf-8'), ('Content-Length', str(len(b))), ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')):
                self.send_header(a, v)
            self.end_headers()
            self.wfile.write(b)

        def robota(self, f):
            try:
                self.daj(200, f())
            except Blad as e:
                self.daj(e.kod, {'blad': e.powod})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            except Exception as e:
                print('błąd:', repr(e), file=sys.stderr, flush=True)
                self.daj(500, {'blad': 'serwer'})

        def do_GET(self):
            sc = self.path.split('?')[0]
            # druga górka leży w pliku obok pierwszej
            plik = gra and (gra if sc in ('/', '/index.html') else os.path.join(os.path.dirname(os.path.abspath(gra)), 'na_sanki2.html') if sc == '/na_sanki2.html' else None)
            if plik and os.path.exists(plik):
                with open(plik, 'rb') as f:
                    b = f.read()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            # identyfikator idzie w nagłówku, a nie w adresie, żeby nie trafiał do dzienników serwera
            id_ = self.headers.get('X-Gracz')
            kto = urllib.parse.parse_qs(self.path.partition('?')[2]).get('kto', [''])[0][:16]
            self.robota(lambda: baza.dla_graczy(skrot(id_) if id_ else None) if sc.endswith('/rekordy') else baza.duchy(skrot(id_) if id_ else None, kto) if sc.endswith('/duchy') else self.nie_ma())

        def do_POST(self):
            self.robota(self.przyjmij)

        def nie_ma(self):
            raise Blad(404, 'adres')

        def przyjmij(self):
            if not self.path.endswith('/rekordy'):
                self.nie_ma()
            if self.headers.get_content_type() != 'application/json':
                raise Blad(415, 'typ')
            n = self.headers.get('Content-Length', '')
            if not n.isdigit() or int(n) > 2000:
                raise Blad(413, 'rozmiar')
            tresc = self.rfile.read(int(n))
            if not zapisy.wolno(self.skad()):
                raise Blad(429, 'za-czesto')
            try:
                d = json.loads(tresc)
            except ValueError:
                raise Blad(400, 'json')
            if not isinstance(d, dict):
                raise Blad(400, 'json')
            id_ = skrot(d.get('id'))
            nick, trasa, powod = czysty_nick(d.get('nick')), None, None
            try:
                w = wynik_z(d)
                if w:
                    trasa, brz, powod = ocen_trase(d.get('t'), w[1], w[2])
                    if brz == 0 and w[3] > MAX_STYL + 10:   # premia za brzuch nie należy się zjazdowi na siedząco
                        raise Blad(400, 'wynik', f'styl {w[3]} na siedząco')
            except Blad as e:
                print(f"odrzucony ({e.szczegol or 'poza limitem'}): {nick}, m={repr(d.get('m'))[:20]}, k={repr(d.get('k'))[:20]}, s={repr(d.get('s'))[:20]}", file=sys.stderr, flush=True)
                raise
            if powod:
                print(f'bez ducha ({powod}): {nick}, {w[0]} pkt, {w[1]:.1f} m, {w[2]:.1f} km/h', file=sys.stderr, flush=True)
            baza.zapisz(id_, nick, w, lambda: nowi.wolno(self.skad()), trasa)
            return baza.dla_graczy(id_)

        def log_message(self, *a):
            pass

    return O


class Serwer(ThreadingHTTPServer):
    request_queue_size = 512

    def __init__(self, adres, obsluga):
        self.kolejka = Queue(maxsize=256)
        self.watki = []
        super().__init__(adres, obsluga)

        # Dostęp do bazy i tak ma tylko jeden wątek naraz
        for _ in range(8):
            w = threading.Thread(target=self.obsluguj, daemon=True)
            w.start()
            self.watki.append(w)

    def process_request(self, request, client_address):
        self.kolejka.put((request, client_address))

    def obsluguj(self):
        while True:
            zadanie = self.kolejka.get()

            if zadanie is None:
                return

            self.process_request_thread(*zadanie)

    def server_close(self):
        super().server_close()

        for _ in self.watki:
            self.kolejka.put(None)

        for w in self.watki:
            w.join()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = a.add_subparsers(dest='co', required=True)
    x = s.add_parser('serwer'); x.add_argument('--port', type=int, default=8790); x.add_argument('--gra')
    x = s.add_parser('lista'); x.add_argument('ile', type=int, nargs='?', default=50)
    x = s.add_parser('usun'); x.add_argument('nick')
    x = s.add_parser('kopia'); x.add_argument('plik')
    w = a.parse_args()
    kat = os.environ.get('REKORDY_DANE', '/var/lib/sanki90-rekordy')
    if not os.path.isdir(kat):
        sys.exit(f'Nie ma katalogu {kat}. Ustaw REKORDY_DANE.')
    baza = Baza(os.path.join(kat, 'rekordy.db'))
    if w.co == 'serwer':
        srv = Serwer(('127.0.0.1', w.port), obsluga(baza, w.gra))
        print(f'Rekordy: http://127.0.0.1:{srv.server_port}', flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
    elif w.co == 'lista':
        for i, r in enumerate(baza.lista(ile=w.ile)['lista'], 1):
            print(f"{i:4}. {r['p']:6} pkt  {r['n']:<16}  {r['m']} m × {r['k']} km/h + {r['s']}{'  (brzydki nick, gracze widzą „Gracz”)' if brzydki(r['n']) else ''}")
    elif w.co == 'usun':
        print('Usunięto.' if baza.usun(w.nick) else 'Nie ma takiego nicka.')
    else:
        with sqlite3.connect(w.plik) as d:
            baza.b.backup(d)
        print('Zapisano kopię:', w.plik)


if __name__ == '__main__':
    main()
