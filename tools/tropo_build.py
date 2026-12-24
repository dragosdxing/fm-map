#!/usr/bin/env python3
"""Genereaza tropo.json pentru fm-map (stratul "Tropo forecast").

Ruleaza din GitHub Actions la fiecare 6 ore (vezi .github/workflows/tropo.yml).
Ia prognoza Open-Meteo pe o grila de 0.4 grade peste RO + MD si calculeaza acelasi
indice ca pagina (gradientul refractivitatii pe straturi >= 60 m + ceata / inversiune /
vant / instabilitate). Pagina citeste tropo.json si afiseaza harta instant.
Date meteo: Open-Meteo.com (CC BY 4.0), uz necomercial.
Fara dependinte externe (doar biblioteca standard Python).
"""
import json, math, sys, time, urllib.request, urllib.error

LEVELS = [1000, 975, 950, 925, 850]
HEIGHTS = [80, 120]
STEP = 0.4
LAT = [round(43.4 + STEP * i, 2) for i in range(int((48.61 - 43.4) / STEP) + 1)]
LON = [round(20.0 + STEP * i, 2) for i in range(int((30.61 - 20.0) / STEP) + 1)]
MAX_H, MIN_LAYER, MAX_LAYER = 3000, 60, 500
CHUNK, PAUSE = 150, 65          # puncte per cerere / pauza intre cereri (limita pe minut a API-ului)
FOG_GOOD, FOG_BAD, FOG_NEUTRAL, FLAG_UNSTABLE = 1, 2, 3, 4
OUT = sys.argv[1] if len(sys.argv) > 1 else 'tropo.json'


def hourly_vars():
    v = ['temperature_2m', 'relative_humidity_2m', 'surface_pressure', 'visibility', 'weather_code', 'wind_speed_10m', 'cape']
    v += ['temperature_%dm' % h for h in HEIGHTS]
    for L in LEVELS:
        v += ['temperature_%dhPa' % L, 'relative_humidity_%dhPa' % L, 'geopotential_height_%dhPa' % L]
    return ','.join(v)


def fetch(lats, lons):
    url = ('https://api.open-meteo.com/v1/forecast?latitude=' + ','.join(map(str, lats)) +
           '&longitude=' + ','.join(map(str, lons)) + '&hourly=' + hourly_vars() +
           '&forecast_days=3&timezone=Europe%2FBucharest')
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'fm-map-tropo'}), timeout=120) as r:
                d = json.loads(r.read().decode())
                return d if isinstance(d, list) else [d]
        except urllib.error.HTTPError as e:
            print('HTTP', e.code, '- retry', attempt + 1, file=sys.stderr)
            time.sleep(70)
        except Exception as e:
            print('error', e, '- retry', attempt + 1, file=sys.stderr)
            time.sleep(20)
    raise SystemExit('Open-Meteo unavailable')


def dew_point(t, rh):
    rh = max(1.0, min(100.0, rh))
    g = math.log(rh / 100) + 17.67 * t / (t + 243.5)
    return 243.5 * g / (17.67 - g)


def rh_from(t, td):
    return 100 * math.exp(17.67 * td / (td + 243.5) - 17.67 * t / (t + 243.5))


def refractivity(t, td, p):
    e = 6.112 * math.exp(17.67 * td / (td + 243.5))
    tk = t + 273.15
    return 77.6 / tk * (p + 4810 * e / tk)


def profile(loc, i):
    H = loc['hourly']
    elev = float(loc.get('elevation') or 0)
    t2, rh2, ps = H['temperature_2m'][i], H['relative_humidity_2m'][i], H['surface_pressure'][i]
    if t2 is None or rh2 is None or ps is None:
        return None
    pts = [dict(h=2.0, t=t2, td=dew_point(t2, rh2), p=ps)]
    for L in LEVELS:
        z, t, rh = H['geopotential_height_%dhPa' % L][i], H['temperature_%dhPa' % L][i], H['relative_humidity_%dhPa' % L][i]
        if z is None or t is None or rh is None or L >= ps:
            continue
        h = z - elev
        if h < 25:
            continue
        pts.append(dict(h=h, t=t, td=dew_point(t, rh), p=L))
    pts.sort(key=lambda q: q['h'])
    upper = pts[1:]
    for hh in HEIGHTS:
        t = (H.get('temperature_%dm' % hh) or [None] * (i + 1))[i]
        if t is None:
            continue
        up = next((q for q in upper if q['h'] > hh), None)
        if not up:
            continue
        f = (hh - 2) / (up['h'] - 2)
        td = min(t, pts[0]['td'] + (up['td'] - pts[0]['td']) * f)
        pts.append(dict(h=hh, t=t, td=td, p=ps * math.exp(-(hh - 2) / 8400)))
    prof = [dict(h=q['h'], t=q['t'], td=q['td'], N=refractivity(q['t'], q['td'], q['p']))
            for q in sorted(pts, key=lambda q: q['h']) if q['h'] <= MAX_H]
    g = lambda k: (H.get(k) or [None] * (i + 1))[i]
    sfc = dict(vis=g('visibility'), wc=g('weather_code'), wind=g('wind_speed_10m'), cape=g('cape'))
    return prof, sfc


def analyze(ps):
    if not ps:
        return None
    prof, sfc = ps
    if len(prof) < 2:
        return None
    g_min = math.inf
    for a in range(len(prof)):
        if prof[a]['h'] > 2000:
            break
        for b in range(a + 1, len(prof)):
            dh = prof[b]['h'] - prof[a]['h']
            if dh < MIN_LAYER:
                continue
            if dh > MAX_LAYER:
                break
            g_min = min(g_min, (prof[b]['N'] - prof[a]['N']) / dh * 1000)
    if not math.isfinite(g_min):
        return None
    x = -g_min
    idx = 0 if x <= 40 else ((x - 40) / 117 * 4 if x < 157 else 4 + (x - 157) / 50)
    top = prof[0]
    for p in prof:
        if p['h'] <= 600 and p['t'] > top['t']:
            top = p
    dT, inv_top = top['t'] - prof[0]['t'], top['h']
    above = next((p for p in prof if p['h'] > inv_top + 1), None)
    rh_above = rh_from(above['t'], above['td']) if above else None
    wc, vis = sfc['wc'], sfc['vis']
    fog = wc in (45, 48) or (vis is not None and vis < 1000)
    fog_type = 0
    if fog:
        if dT >= 2 and rh_above is not None and rh_above <= 75:
            fog_type = FOG_GOOD
            idx = max(idx, 3 + min(3, (dT - 2) * 0.5 + (75 - rh_above) / 25))
        elif dT < 1 or (rh_above is not None and rh_above >= 90):
            fog_type = FOG_BAD
            idx = min(idx, 2)
        else:
            fog_type = FOG_NEUTRAL
    wind = sfc['wind']
    if wind is not None:
        if wind > 25:
            idx *= 0.6
        elif wind > 15:
            idx *= 0.8
    idx = max(0.0, min(12.0, math.floor(idx * 10 + 0.5) / 10))   # = Math.round din JS
    unstable = sfc['cape'] is not None and sfc['cape'] > 300 and idx >= 2
    return idx, fog_type + (FLAG_UNSTABLE if unstable else 0)


def main():
    pts = [(la, lo, r * len(LON) + c) for r, la in enumerate(LAT) for c, lo in enumerate(LON)]
    locs = []
    for k in range(0, len(pts), CHUNK):
        if k:
            time.sleep(PAUSE)
        part = pts[k:k + CHUNK]
        print('fetch', k, '-', k + len(part), 'of', len(pts), file=sys.stderr)
        locs += fetch([p[0] for p in part], [p[1] for p in part])
    times = locs[0]['hourly']['time']
    n = len(pts)
    idx = [[None] * n for _ in times]
    flag = [[0] * n for _ in times]
    for (la, lo, key), loc in zip(pts, locs):
        for i in range(len(times)):
            a = analyze(profile(loc, i))
            if a:
                idx[i][key], flag[i][key] = a
    out = dict(fetched=int(time.time() * 1000), step=STEP, lat=LAT, lon=LON, times=times, idx=idx, flag=flag,
               source='Open-Meteo.com (CC BY 4.0)')
    with open(OUT, 'w') as f:
        json.dump(out, f, separators=(',', ':'))
    print('wrote', OUT, len(times), 'hours x', n, 'points', file=sys.stderr)


if __name__ == '__main__':
    main()
