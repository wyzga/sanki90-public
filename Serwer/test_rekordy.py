"""Sprawdza API rekordów na tymczasowej bazie: python Serwer/test_rekordy.py"""
import base64, json, os, struct, sys, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rekordy as R


class T(unittest.TestCase):
    def setUp(self):
        self.kat = tempfile.TemporaryDirectory()
        self.baza = R.Baza(os.path.join(self.kat.name, 'r.db'))
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), R.obsluga(self.baza))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.ip = '1.2.3.4'

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.baza.b.close(); self.kat.cleanup()

    def pytaj(self, d=None, id_=None, typ='application/json', surowe=None):
        b = surowe if surowe is not None else json.dumps(d).encode() if d is not None else None
        h = {'X-Real-IP': self.ip, **({'Content-Type': typ} if b is not None else {}), **({'X-Gracz': id_} if id_ else {})}
        try:
            with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{self.srv.server_port}/rekordy', b, h)) as o:
                return o.status, json.load(o)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def wyslij(self, i, nick, m=40.0, k=25.0, s=0, **x):
        return self.pytaj({'id': f'{i:032x}', 'nick': nick, 'm': m, 'k': k, 's': s, **x})

    def test_najlepszy_wynik_i_miejsce(self):
        self.wyslij(1, 'Ala', 30); self.wyslij(2, 'Olek', 50, s=120)
        kod, o = self.wyslij(1, 'Ala', 40.04, 25.02)
        self.assertEqual((kod, o['ile'], o['ja']['miejsce'], o['ja']['p']), (200, 2, 2, 1002))
        self.assertEqual(self.wyslij(1, 'Ala', 10)[1]['ja']['p'], 1002)          # gorszy nie psuje
        self.assertEqual([r['n'] for r in o['lista']], ['Olek', 'Ala'])
        self.assertEqual([r.get('ja') for r in o['lista']], [None, 1])
        self.assertNotIn('id', json.dumps(o))
        self.assertNotIn('ja', self.pytaj()[1])
        self.assertEqual(self.pytaj(id_=f'{2:032x}')[1]['ja']['miejsce'], 1)

    def test_remis_wygrywa_wczesniejszy(self):
        for i in range(1, 26): self.wyslij(i, f'Gracz {i}')
        o = [self.pytaj(id_=f'{i:032x}')[1] for i in range(1, 21)]
        self.assertEqual(sorted(x['ja']['miejsce'] for x in o), sorted({x['ja']['miejsce'] for x in o}))
        self.assertEqual(len(o[0]['lista']), R.ILE)
        for x in o:
            if x['ja']['miejsce'] <= R.ILE: self.assertTrue(x['lista'][x['ja']['miejsce'] - 1].get('ja'))

    def test_nick(self):
        self.wyslij(1, 'Żaneta')
        self.assertEqual(self.wyslij(2, 'ŻANETA '), (409, {'blad': 'zajety'}))
        self.assertEqual(self.wyslij(2, '  Jan   Kos ')[1]['ja']['n'], 'Jan Kos')
        self.assertEqual(self.pytaj({'id': f'{2:032x}', 'nick': 'Janek'})[1]['ja']['n'], 'Janek')
        self.assertEqual(self.pytaj({'id': f'{3:032x}', 'nick': 'Nowa'})[1]['ile'], 2)   # sam nick nie tworzy wpisu
        for n in ('', 'a', 'x' * 17, '<b>x</b>', '...', 'a\u202eb', 5, None): self.assertEqual(self.wyslij(4, n)[1], {'blad': 'nick'}, n)
        for n in ('KURWA', 'k u r w a', 'Ch0j chuuj', 'fuuck'): self.assertEqual(self.wyslij(4, n)[1], {'blad': 'brzydki'}, n)
        for n in ('Hubert', 'Piotrek', "O'Hara", 'Sanki_90', 'Żółć', 'Pies'): R.czysty_nick(n)

    def test_brzydkie_slowa(self):
        for n in ('kurva', 'qrwa', 'kórwa', 'Кurwа', 'ᴋᴜʀᴡᴀ', 'k1u1r1w1a', 'ku4wa', 'xXkurwaXx', 'chój', 'ch0j', 'хуй', 'p1zda', 'j3b4c', 'jeb się', 'Dup4', 'MalaDupa', 'd u p a', 'DuPa', 'cipka', 'gówno',
                  'suka', 'сука', 'sraka', 'debil', 'HWDP', '14 88', 'N4zi', 'sh1t', 'b1tch', 'fvck', 'pussy', 'penis'): self.assertTrue(R.brzydki(n), n)
        # te nicki zawierają podobne litery, ale nic złego nie znaczą
        for n in ('Chójnacki', 'Chojnacki', 'Jebediah', 'Edu Pablo', 'Sebastian', 'Kurczak', 'Pikachu', 'Sukces', 'Janusz', 'Tabitha', 'Scunthorpe', 'Essex', 'Dickens', 'Torpedo', 'Nazir', 'Ishita', 'Rowerzysta',
                  'Pedałowicz', 'Marcin1988', 'Tit4n', 'Assassin', 'As 4', 'Владимир', 'Еее', 'Łukasz', 'Kupa'): self.assertFalse(R.brzydki(n), n)

    def test_stary_brzydki_nick_jest_ukryty(self):
        self.wyslij(1, 'Ala', 50); self.wyslij(2, 'Olek', 30); self.baza.b.execute("UPDATE gracze SET nick = 'Dupa', klucz = 'dupa' WHERE nick = 'Ala'")
        o = self.pytaj(id_=f'{1:032x}')[1]
        self.assertEqual(([r['n'] for r in o['lista']], o['ja']['n'], o['ja']['p']), (['Gracz', 'Olek'], 'Gracz', 1250))
        self.assertEqual(self.wyslij(1, 'Dupa', 60)[1], {'blad': 'brzydki'})
        self.assertEqual(self.wyslij(1, 'Ala', 60)[1]['ja']['n'], 'Ala')

    def test_oszustwa(self):
        for x in ({'m': 96}, {'k': 37}, {'m': 99.99, 'k': 32.99}, {'m': -1}, {'s': 5000}, {'s': 15}, {'s': 1.5}, {'k': None}, {'k': True}, {'m': '40'}, {'m': 0}):
            self.assertEqual(self.wyslij(1, 'Ala', **x), (400, {'blad': 'wynik'}), x)
        self.assertEqual(self.pytaj(surowe=b'{"id":"' + b'0' * 32 + b'","nick":"Ala","m":NaN,"k":2,"s":0}')[1], {'blad': 'wynik'})
        self.assertEqual(self.pytaj({'id': 'x', 'nick': 'Ala'})[0], 400)
        self.assertEqual(self.pytaj([1])[0], 400)
        self.assertEqual(self.pytaj(surowe=b'{')[0], 400)
        self.assertEqual(self.pytaj({'a': 1}, typ='text/plain')[0], 415)
        self.assertEqual(self.pytaj({'a': 'x' * 2000})[0], 413)
        self.assertEqual(self.pytaj()[1]['ile'], 0)

    def test_limity(self):
        self.assertEqual([self.wyslij(i, f'Nowy {i}')[0] for i in range(R.NOWYCH_NA_GODZINE + 1)][-2:], [200, 429])
        self.ip = '5.6.7.8'; self.assertEqual([self.wyslij(0, 'Nowy 0')[0] for _ in range(R.NA_MINUTE + 1)][-2:], [200, 429])

    def test_wygasanie_limitu(self):
        from unittest.mock import patch

        limit = R.Limit(2, 60)

        with patch.object(R, 'time') as zegar:
            zegar.monotonic.return_value = 0
            self.assertTrue(limit.wolno('A'))
            self.assertTrue(limit.wolno('B'))

            zegar.monotonic.return_value = 10
            self.assertTrue(limit.wolno('A'))
            self.assertFalse(limit.wolno('A'))

            zegar.monotonic.return_value = 60
            self.assertTrue(limit.wolno('C'))
            self.assertNotIn('B', limit.kto)
            self.assertTrue(limit.wolno('A'))
            self.assertFalse(limit.wolno('A'))

    def trasa(self, m=40.0, k=25.0, x=1910, z=1200, brz=0):
        """Prosta jazda ze stałą prędkością k na odległość m, ze szczytu górki."""
        n = max(2, round(m / (k / 3.6 * R.KROK_T))); d = m / .02 / n; o = 0; b = struct.pack('<Bhhh', brz, x, z, 0)
        for i in range(n): q = round(d * (i + 1)) - o; o += q; b += struct.pack('<bbBb', 0, -q, 0, 0)
        return base64.b64encode(b).decode()

    def duchy(self, i=None, kto=''):
        self_ = {'X-Real-IP': self.ip, **({'X-Gracz': f'{i:032x}'} if i else {})}
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{self.srv.server_port}/duchy?kto=' + urllib.parse.quote(kto), headers=self_)) as o: return json.load(o)['duchy']

    def test_duchy(self):
        self.wyslij(1, 'Stary', 60); self.assertEqual(self.duchy(), [])                    # rekord sprzed duchów nie ma trasy
        self.wyslij(1, 'Stary', 30, t=self.trasa(30)); self.wyslij(2, 'Ala', 40, t=self.trasa(40)); o = self.wyslij(3, 'Żaneta', 50, t=self.trasa(50))[1]
        self.assertEqual([(r['n'], r['p'], r.get('d')) for r in o['lista']], [('Stary', 1500, 1), ('Żaneta', 1250, 1), ('Ala', 1000, 1)])
        self.assertEqual([(r['n'], r['p']) for r in self.duchy()], [('Żaneta', 1250), ('Ala', 1000), ('Stary', 750)])
        self.assertEqual([r['n'] for r in self.duchy(2)], ['Żaneta', 'Stary'])              # bez samego siebie
        self.wyslij(2, 'Ala', 20, t=self.trasa(20)); self.assertEqual(self.duchy()[1]['p'], 1000)   # gorsza trasa nie psuje
        for i in range(4, 30): self.ip = f'9.9.9.{i}'; self.wyslij(i, f'Gracz {i}', 50 + i, t=self.trasa(50 + i))
        o = self.duchy(2); self.assertEqual(len(o), 18); self.assertEqual(o[-1]['n'], 'Żaneta'); self.assertEqual(o[0]['n'], 'Gracz 29')
        self.assertNotIn('Stary', [r['n'] for r in o]); self.assertIn('Stary', [r['n'] for r in self.duchy(2, 'stary')])
        self.baza.usun('Żaneta'); self.assertNotIn('Żaneta', [r['n'] for r in self.duchy()])

    def test_zla_trasa(self):
        t = self.trasa(40)
        self.assertTrue(R.trasa_z(t, 40, 25)); self.assertTrue(R.trasa_z(self.trasa(95, 36), 95, 36))
        for x in (None, 5, '', 'żółć', t[:-4], t + 'AAAA', self.trasa(30), self.trasa(40, 40), self.trasa(40, 12), 'A' * 5000): self.assertIsNone(R.trasa_z(x, 40, 25), x)
        self.assertIsNone(R.trasa_z(self.trasa(20, 15, x=30000), 20, 15))
        self.assertEqual(self.wyslij(1, 'Ala', 40, t='bzdura')[1]['ja']['p'], 1000); self.assertEqual(self.duchy(), [])   # wynik zostaje, ducha nie ma

    def test_niemozliwa_trasa(self):
        # tak oszukał gracz z 25 grudnia: 43 s jazdy, start 75 m od górki; takiej trasy gra nie nagra, więc wynik też przepada
        self.assertEqual(self.wyslij(1, 'Ala', 40, 4, t=self.trasa(40, 4)), (400, {'blad': 'wynik'}))
        self.assertEqual(self.wyslij(1, 'Ala', 40, 25, t=self.trasa(40, 25, x=-5542, z=104)), (400, {'blad': 'wynik'}))
        self.assertEqual(self.wyslij(1, 'Ala', 20, 15, t=self.trasa(20, 15, x=-5542, z=104))[1]['ja']['p'], 300)   # wolno, z dala od górki: można
        self.assertEqual(self.duchy(), [{'n': 'Ala', 'p': 300, 't': self.trasa(20, 15, x=-5542, z=104)}])

    def test_styl_na_siedzaco(self):
        self.assertEqual(self.wyslij(1, 'Ala', 40, 25, R.MAX_STYL + 100, t=self.trasa()), (400, {'blad': 'wynik'}))
        self.assertEqual(self.wyslij(1, 'Ala', 40, 25, R.MAX_STYL + 100, t=self.trasa(brz=1))[1]['ja']['p'], 1000 + R.MAX_STYL + 100)
        self.assertEqual(self.wyslij(2, 'Olek', 40, 25, R.MAX_STYL + 100)[1]['ja']['p'], 1000 + R.MAX_STYL + 100)   # bez trasy nie wiadomo, więc premia się mieści

    def test_usuwanie(self):
        self.wyslij(1, 'Ala'); self.assertEqual((self.baza.usun('ala'), self.baza.usun('ala')), (1, 0))


unittest.main()
