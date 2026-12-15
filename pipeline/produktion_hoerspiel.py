"""Hoerspielspur der neuen Stage 500 (Etappe 4, 14.12.2026): Figurenstimmen, danach nur diese Saetze neu ausrichten.

  bedarf(e, m, rg, korr, neu)   was zu tun ist (Saetze, Figurenabschnitte) und wie viel Text das ist (Kosten)
  kosten(p, al, hoerer)         {vc, fa, pruefung} in USD, dieselbe Rechnung vor dem Lauf und vor jeder Wiederholung
  pruefen(e, p)                 Werkzeuge und VC-Zielstimmen vorhanden? (vor der ersten Ausgabe)
  laufen(...)                   VC -> Einbau -> MMS_FA -> Raender -> Whisper -> Befund, schlechte Saetze noch einmal
  bewerten(e, m, rg, korr)      Messwerte + Regler -> Befund (kostet nichts)

Quelle ist der fertig geschnittene Hoerbuch-Satz mit seinen Redeabschnitten (produktion_saetze.abschnitte). Erst wenn
die Hoerbuchspur steht, wird umgewandelt: eine Aufnahme, die noch ersetzt wird, kostet so keine VC.

Aus dem Bestand, unveraendert: s511 (quelle_schneiden, vc_lauf mit gpu_overlay/vc_modal.py, montage = Korrektur je Figur,
Pegel an die Erzaehlerstuecke, Ueberblendung), abschnitt_pruefung.urteil (Wort in falscher Stimme), schnittkern.
Die Ablage ist eigen: work/_500/<lg>/src|vc.

Wortzeiten: VC und Korrektur verschieben Laute, darum MMS_FA auf genau diesen Clip. Alle anderen Saetze der Spur sind die
der Hoerbuchspur, mit deren Zeiten.

Wiederholung: ChatterboxVC wuerfelt bei jedem Lauf neu. VC_NEU-Befunde bekommen deshalb bis zu 'versuche' weitere Laeufe,
aber nur, wenn der Hoerbuch-Satz selbst in Ordnung ist. 'wort_in_falscher_stimme' liegt an der Grenze im Satz und geht
gleich auf die Hoerliste (Korrektur 'abschnitte' in 500_korrekturen.json).
"""
import json
import os

from config import config
from pipeline import manifest, mock, produktion_vertrag as V, usage_log
from pipeline import produktion_fliessband as F
from pipeline import produktion_motoren as M
from pipeline import produktion_saetze as S

SPUR, ERZ = "hoerspiel", V.ERZ
VC_NEU = (S.RUECKGABE - {"clipping"}) | {"vc_fehlt"}     # zu laut ist jeder Versuch gleich: Spitzen begrenzt s511.montage
VC_FASSUNG = 2                   # 2: Clips der Stimmwandlung nicht mehr gekappt (14.12.2026)
BREMSE_SAETZE = 20               # ab so vielen Saetzen: faellt ein grosser Teil durch, liegt es nicht am Zufall


# ============================================================ Planung
def _ziel_hash(pfad, merk={}):
    """Inhalt der Zielstimme: wird der Klon-Clip ersetzt, muss die Figur neu umgewandelt werden."""
    p = os.path.join(config.BASE_DIR, pfad or "")
    if not pfad or not os.path.exists(p):
        return None
    k = (p, tuple(manifest._sig(p)))
    if k not in merk:
        merk[k] = manifest.hash_datei(p)
    return merk[k]


def _index(werk, lg):
    from pipeline import s511_vc_fish as s511
    p = os.path.join(s511.vc_dir(werk, lg, "500"), "index.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _vc_soll(e, hb):
    """{abschnitt-id: Hash} der Figurenabschnitte eines Hoerbuch-Satzes (Aufnahme, Lage, Zielstimme)."""
    from pipeline import s511_vc_fish as s511
    fig = e["stimmen"]["figuren"]
    return {s["id"]: manifest.hash_obj({"d": hb["roh"]["datei_hash"], "a": s["a"], "b": s["b"], "v": [s511.VERSION, VC_FASSUNG],
                                        "z": [fig[s["fig"]]["vc_ziel"], _ziel_hash(fig[s["fig"]]["vc_ziel"])]})
            for s in hb["spannen"] if s["fig"] != ERZ and s511.hat_ton(s)}


def _einzeln(satz, e):
    """Abschnitte, die Whisper einzeln hoert: nur in Saetzen mit mehreren Stimmen, reine Satzzeichen nie."""
    from pipeline import abschnitt_pruefung as AP
    sp = [a for a in satz["spannen"] if S.mit_wort(a)]
    return sp if AP.gemischt(sp, e["stimmen"]["figuren"]) else []


def bedarf(e, m, rg, korr, neu_bloecke=(), nochmal=()):
    """neu_bloecke: Bloecke, die dieser Lauf erst noch vertont oder neu ausrichtet (Umfang aus dem Text geschaetzt).
    nochmal: tids, deren Figurenstimmen noch einmal umzuwandeln sind.
    -> {soll, vc_soll, saetze: [satz], vc: [(tid, abschnitt)], ohne: [tid], vc_n, vc_zeichen, fa_zeichen, hoer_n, hoer_zeichen}"""
    from pipeline import s511_vc_fish as s511
    werk, lg = e["werk"], e["sprache"]
    text = {a["id"]: a["text"] for b in e["bloecke"] for a in b["abschnitte"]}
    heim = {i: b["id"] for b in e["bloecke"] for i in b["ids"]}
    idx, vdir = _index(werk, lg), s511.vc_dir(werk, lg, "500")
    p = {"soll": {}, "vc_soll": {}, "saetze": [], "vc": [], "ohne": [], "vc_n": 0, "vc_zeichen": 0, "fa_zeichen": 0,
         "hoer_n": 0, "hoer_zeichen": 0}
    for s in S.saetze_von(e, SPUR):
        t, hb, x = s["id"], m.get(f"hoerbuch/{s['id']}"), m.get(f"{SPUR}/{s['id']}") or {}
        fig = [a for a in s["spannen"] if a["fig"] != ERZ and S.mit_wort(a)]
        n = sum(len(a["text"]) for a in s["spannen"])
        erst = heim.get(s["spannen"][0]["id"]) in neu_bloecke or not hb or not hb.get("roh")
        if erst:
            if not hb:
                p["ohne"].append(t)
            wandeln = [a["id"] for a in fig]
        else:
            ein = _vc_soll(e, hb)
            p["vc_soll"].update(ein)
            auf = manifest.hash_obj({"sp": hb["spannen"], "r": hb["roh"]["datei_hash"], "vc": ein})
            p["soll"][t] = V.satz_hash(e, s, SPUR, auf, hb["tempo"], rg)
            wandeln = [i for i, h in ein.items()
                       if t in nochmal or idx.get(i) != h or not os.path.exists(os.path.join(vdir, f"{i}.wav"))]
            if not (wandeln or x.get("eingang") != p["soll"][t] or not S._roh_aktuell(m, x)
                    or (x["messung"]["vc"]["fehlt"])):
                if not s.get("fremdsprache") and (not x.get("sprache") or x["sprache"].get("fehler")):
                    p["hoer_n"] += 1
                    p["hoer_zeichen"] += n
                continue
            p["saetze"].append(s)
            p["vc"] += [(t, a) for a in hb["spannen"] if a["id"] in wandeln]
        p["vc_n"] += len(wandeln)
        p["vc_zeichen"] += sum(len(text.get(i, "")) for i in wandeln)
        p["fa_zeichen"] += n
        if not s.get("fremdsprache"):
            p["hoer_n"] += 1 + len(_einzeln(s, e))
            p["hoer_zeichen"] += n * (2 if _einzeln(s, e) else 1)
    return p


def _warm(p, hoerer):
    """Whisper vorwaermen, solange die Stimmwandlung laeuft (15.12.2026): danach hoeren ohne Warten auf eine L4.
    Nur wenn umgewandelt und danach auf Modal gehoert wird (unter spuren.lokal_unter() Saetzen rechnet die CPU)."""
    from pipeline import spuren as SP
    return bool(hoerer and p["vc_n"] and p["hoer_n"] and not SP.lokal(p["hoer_n"])
                and hasattr(hoerer, "vorwaermen") and hasattr(hoerer, "warm_kosten"))


def kosten(p, al, hoerer, tempo=1.0):
    """Wie s511.planen (Dialogsekunden x RTF + Ladezeit je Container), Sekunden aus der Zeichenzahl.
    pruefung enthaelt den Leerlauf warmer Whisper-Container ueber die Dauer der Stimmwandlung (_warm)."""
    from pipeline import s511_vc_fish as s511
    if mock.aktiv():
        return {"vc": 0.0, "fa": 0.0, "pruefung": 0.0}
    sek = p["vc_zeichen"] / M.ZEICHEN_JE_S / (tempo or 1.0)
    gpu = sek * s511.RTF + s511.LADEZEIT_S * s511.teile_zahl(sek) if p["vc_n"] else 0.0
    h = hoerer.kosten(p["hoer_n"], p["hoer_zeichen"]) if hoerer and p["hoer_n"] else 0.0
    if _warm(p, hoerer):                                       # Wandzeit der VC: je Container Anteil + Ladezeit
        wand = M.WARM_VORLAUF_S if M.warm_spaet(p["hoer_n"]) else sek * s511.RTF / s511.teile_zahl(sek) + s511.LADEZEIT_S
        h += hoerer.warm_kosten(wand, M.warm_zahl(p["hoer_n"]))
    return {"vc": gpu / 3600 * float(getattr(config, "MODAL_A10G_USD_H", 1.10)),
            "fa": al.kosten(p["fa_zeichen"]) if p["fa_zeichen"] else 0.0, "pruefung": h}


def pruefen(e, p):
    """Fehlertext oder None: Modal, parselmouth (nur bei Korrektur), Zielstimme je Figur."""
    from pipeline import s510_hoerspiel_hybrid as s510, s511_vc_fish as s511
    if mock.aktiv() or not p["fa_zeichen"]:
        return None
    figuren = {a["fig"] for s in S.saetze_von(e, SPUR) for a in s["spannen"]} - {ERZ}
    fig = {f: e["stimmen"]["figuren"][f] for f in figuren}
    if fe := s511.werkzeug(bool(p["vc_n"]), any(s510._korr_aktiv(x.get("korrektur")) for x in fig.values())):
        return fe
    if fehlt := sorted(f"{x['vc_ziel']} ({f})" for f, x in fig.items() if not _ziel_hash(x["vc_ziel"])):
        return "VC-Zielstimme fehlt: " + ", ".join(fehlt[:5])
    return None


# ============================================================ Umwandeln und einbauen
class _Quelle:
    """Sicht von s511.vc_lauf auf das neue Manifest: der Hoerbuch-Satz vor der Lautheit."""
    def __init__(self, m):
        self.m, self._abs = m, m._abs

    def get(self, k):
        return self.m.get("hoerbuch/" + k.split("/", 1)[1])["roh"]


def _umwandeln(e, m, p):
    from pipeline import s511_vc_fish as s511
    sek = sum(a["b"] - a["a"] for _, a in p["vc"])
    auftrag = {"vc_neu": p["vc"], "ens": e["stimmen"]["figuren"], "vc_soll": p["vc_soll"], "dial_s": round(sek, 1),
               "gpu_s": round(sek * s511.RTF + s511.LADEZEIT_S * s511.teile_zahl(sek)), "idx": _index(e["werk"], e["sprache"])}
    for _, a in p["vc"]:                                       # bleibt ein Ergebnis aus, darf kein altes dafuer gelten
        auftrag["idx"].pop(a["id"], None)
    return s511.vc_lauf(e["werk"], e["sprache"], auftrag, _Quelle(m), stage="500")


def _einbauen(e, m, s, p, rg, idx):
    """Figurenstimmen in den Hoerbuch-Satz setzen. -> (Samples, spannen im neuen Clip, Messwerte)"""
    from pipeline import s510_hoerspiel_hybrid as s510, s511_vc_fish as s511
    hb, vdir, vc = m.get(f"hoerbuch/{s['id']}"), s511.vc_dir(e["werk"], e["sprache"], "500"), {}
    x = s510.lesen(m._abs(hb["roh"]["datei"]))
    soll = [a["id"] for a in hb["spannen"] if a["id"] in p["vc_soll"]]
    for i in soll:
        q = os.path.join(vdir, f"{i}.wav")
        if idx.get(i) == p["vc_soll"][i] and os.path.exists(q):
            vc[i] = s510.lesen(q)
    korr = {f: v.get("korrektur") or {} for f, v in e["stimmen"]["figuren"].items()}
    y, _, werte, prot = s511.montage(x, hb["spannen"], vc, korr, {
        "dauer_min": rg["vc_dauer_min"], "dauer_max": rg["vc_dauer_max"], "ueberblend_ms": rg["ueberblend_ms"],
        "lautheit": rg["figur_pegel"], "naht_db": rg["naht_db"]})
    pos, spannen = 0, []
    for a in hb["spannen"]:
        n = len(vc[a["id"]]) if a["id"] in vc else len(x[int(a["a"] * M.SR):int(a["b"] * M.SR)])
        spannen.append({"id": a["id"], "fig": a["fig"], "a": pos / M.SR, "b": (pos + n) / M.SR})
        pos += n
    return y, spannen, {"fehlt": [i for i in soll if i not in vc], "q": {v["id"]: v["q"] for v in prot},
                        "gesamt": round(len(y) / max(1, len(x)), 3), "naht_db": werte["naht_db"]}


def _bauen(e, m, p, rg, al, versuche):
    """Saetze einbauen, ausrichten, auf den Klang zuschneiden, eintragen."""
    from pipeline import s530_wortzeiten as s530
    werk, lg, idx, ersatz = e["werk"], e["sprache"], _index(e["werk"], e["sprache"]), s530._ersatz(e["werk"], e["sprache"])
    ziel, tmp = V.roh_dir(werk, lg, SPUR), os.path.join(config.work_dir(werk), "_500", lg, "einbau")
    os.makedirs(ziel, exist_ok=True)
    os.makedirs(tmp, exist_ok=True)
    text = {a["id"]: a for b in e["bloecke"] for a in b["abschnitte"]}
    teil, jobs = {}, []
    for s in p["saetze"]:
        y, spannen, vc = _einbauen(e, m, s, p, rg, idx)
        pfad = os.path.join(tmp, s["id"] + ".wav")
        M.schreiben(pfad, y)
        lw = F.lautwoerter({"abschnitte": [text[a["id"]] for a in s["spannen"]]})
        teil[s["id"]] = (pfad, spannen, vc, lw)
        if lw:
            jobs.append((s["id"], pfad, [w[2] for w in lw]))
    usage_log.set_context(werk, "500", sprache=lg, teil="fa")
    zeiten = al.rechnen(jobs) if jobs else {}
    for s in p["saetze"]:
        t = s["id"]
        pfad, spannen, vc, lw = teil[t]
        hb, alt = m.get(f"hoerbuch/{t}"), m.get(f"{SPUR}/{t}") or {}
        z = zeiten.get(t) or [None] * len(lw)
        w = [(a[2], *((q[0], q[1], q[2] if len(q) > 2 else None) if q else (None, None, None))) for a, q in zip(lw, z)]
        da = [v for v in w if v[1] is not None]
        snd, sr = M.lesen(pfad)                                # der ganze Clip ist hier ein Block mit einem Satz
        lage = S.lagen(snd, sr, [(da[0][1], max(v[2] for v in da)) if da else None], rg["vor"], rg["nach"])[0]
        felder = S.satz_felder(s, w, lage, snd, sr, os.path.join(ziel, t + ".wav"), ersatz, rg, m)
        felder["messung"].update(kante=hb["messung"]["kante_innen"], vc=vc)
        dauer = felder["dauer"]
        for a in spannen:
            a.update({k: round(min(max(a[k] - lage["a"], 0.0), dauer), 3) for k in ("a", "b")})
        spannen[0]["a"], spannen[-1]["b"] = 0.0, dauer
        gleich = (alt.get("roh") or {}).get("datei_hash") == felder["roh"]["datei_hash"]
        halten = {k: alt[k] for k in ("datei", "datei_hash", "datei_sig") if gleich and k in alt}
        urteil = gleich and alt.get("spannen") == spannen      # andere Grenze im Satz: anderes Wort, andere Stimme
        m.setzen(f"{SPUR}/{t}", p["soll"][t], kapitel=s["kapitel"], block=hb["block"], q=hb["q"], versuche=versuche.get(t, 1),
                 tempo=hb["tempo"], befund=[], aufnahme=manifest.hash_obj(felder["roh"]["datei_hash"]),
                 figuren=sorted({a["fig"] for a in spannen} - {ERZ}), spannen=spannen,
                 sprache=alt.get("sprache") if urteil else None, abschnitte=alt.get("abschnitte") if urteil else None,
                 **felder).update(halten)
        os.remove(pfad)
    m.speichern()


# ============================================================ Hoeren und bewerten
def _hoeren(e, m, hoerer):
    """Whisper: jeder neue Satz im Ganzen, gemischte Saetze zusaetzlich je Redeabschnitt. Ein Buendel."""
    from pipeline import abschnitt_pruefung as AP, s510_hoerspiel_hybrid as s510
    if hoerer is None:
        return 0
    tmp, jobs, offen = os.path.join(config.work_dir(e["werk"]), "_500", e["sprache"], "einbau"), [], S._offen(e, m, SPUR)
    for s, x in offen:
        p = m._abs(x["roh"]["datei"])
        jobs.append((s["id"], p, s["sprechtext"]))
        if teile := _einzeln(s, e):
            y, lage = s510.lesen(p), {a["id"]: a for a in x["spannen"]}
            for sp in teile:
                a = lage[sp["id"]]
                q = os.path.join(tmp, a["id"] + ".wav")
                s510.schreiben(q, y[int(a["a"] * M.SR):int(a["b"] * M.SR)])
                jobs.append((a["id"], q, sp["text"]))
    usage_log.set_context(e["werk"], "500", sprache=e["sprache"], teil="pruefung")
    try:
        res = hoerer.hoeren(jobs) if jobs else {}
    finally:
        for i, p, _ in jobs:
            if os.path.dirname(p) == tmp:
                os.remove(p)
    for s, x in offen:
        x["sprache"], x["abschnitte"] = S.gehoertes(res.get(s["id"]), x), None
        r = [(a["id"], a["text"], res.get(a["id"])) for a in _einzeln(s, e)]
        if r and all(q and not q.get("fehler") for _, _, q in r):
            x["abschnitte"] = AP.urteil([(i, t, q.get("text") or "") for i, t, q in r], e["sprache"])
            x["abschnitte"]["ist"] = {i: q.get("text") or "" for i, _, q in r}
        elif r:
            x["sprache"].setdefault("fehler", "Redeabschnitte nicht gehoert")
    m.speichern()
    return len(offen)


def _zusatz(x, rg):
    """Befunde, die es nur mit Figurenstimme gibt."""
    v, a, out = x["messung"]["vc"], x.get("abschnitte") or {}, []
    lo, hi = float(rg["vc_dauer_min"]), float(rg["vc_dauer_max"])
    if v["fehlt"]:
        out.append("vc_fehlt")
    if any(not lo <= q <= hi for q in [v["gesamt"], *v["q"].values()]) and "dauer" not in x["befund"]:
        out.append("dauer")
    if v["naht_db"] > float(rg["naht_db"]):
        out.append("naht")
    if a.get("seite"):
        out.append("wort_in_falscher_stimme")
    elif a.get("grund"):
        out.append("abschnitt_woerter")
    return out


def bewerten(e, m, rg, korr):
    for s in S.saetze_von(e, SPUR):
        x = m.get(f"{SPUR}/{s['id']}")
        if x and x.get("messung"):
            S.satz_bewerten(s, x, e["sprache"], SPUR, rg, korr, m)
            x["befund"] += _zusatz(x, rg)
    m.speichern()


def _faellig(e, m, rg, korr):
    """tids, bei denen eine weitere Umwandlung helfen kann."""
    lg, out = e["sprache"], []
    for s in S.saetze_von(e, SPUR):
        t = s["id"]
        x, hb = m.get(f"{SPUR}/{t}"), m.get(f"hoerbuch/{t}")
        if x and hb and set(x["befund"]) & VC_NEU and x["versuche"] <= int(rg["versuche"]) \
                and not set(hb["befund"]) & S.RUECKGABE and not S.angenommen(korr, lg, SPUR, t, x):
            out.append(t)
    return out


# ============================================================ Lauf
def laufen(e, m, rg, korr, al, hoerer, rest=None, tempo=1.0, ist=None):
    """Hoerspielspur bis vor die Lautheit. rest: verbleibender freigegebener Betrag (None = keine Grenze).
    ist(): schon gebuchte USD; was hier wirklich ausgegeben wurde, zaehlt gegen rest, wenn es ueber der Schaetzung liegt.
    -> {"saetze": gebaut, "vc": Abschnitte umgewandelt, "zurueck", "gebremst", "abbruch", "usd_geschaetzt"}"""
    r = {"saetze": 0, "vc": 0, "zurueck": 0, "gebremst": None, "abbruch": None, "usd_geschaetzt": 0.0}
    for t in [k.split("/", 1)[1] for k in list(m.eintraege) if k.startswith(SPUR + "/")]:
        if not m.get(f"hoerbuch/{t}"):                         # ohne Quelle keine Figurenstimme
            m.entfernen(f"{SPUR}/{t}")
    S._entfallen(e, m, SPUR)
    versuche, nochmal, vorher = {}, (), ist() if ist else 0.0
    try:
        while True:
            p = bedarf(e, m, rg, korr, nochmal=nochmal)
            usd = sum(kosten(p, al, hoerer, tempo).values())
            bisher = max(r["usd_geschaetzt"], ist() - vorher if ist else 0.0)
            if usd and rest is not None and bisher + usd > rest + 1e-6:
                text = f"freigegebener Betrag reicht nicht ({bisher + usd:.2f} $ noetig, {rest:.2f} $ uebrig)"
                r["gebremst" if nochmal else "abbruch"] = text
                break
            r["usd_geschaetzt"] = round(r["usd_geschaetzt"] + usd, 4)
            warm = _warm(p, hoerer)                            # warm, waehrend VC und FA laufen (offen: nichts);
            if warm and not M.warm_spaet(p["hoer_n"]):         # viele Saetze: erst nach der VC, die FA danach reicht
                hoerer.vorwaermen(M.warm_zahl(p["hoer_n"]))
            if p["vc"]:
                r["vc"] += _umwandeln(e, m, p)[0]
            if warm and M.warm_spaet(p["hoer_n"]):
                hoerer.vorwaermen(M.warm_zahl(p["hoer_n"]))    # Nachrunde und schon warm: tut nichts
            if p["saetze"]:
                _bauen(e, m, p, rg, al, versuche)
                al.schliessen()                                # Whisper wartet oft minutenlang auf eine GPU
                r["saetze"] += len(p["saetze"])
            _hoeren(e, m, hoerer)
            bewerten(e, m, rg, korr)
            nochmal = _faellig(e, m, rg, korr)
            if not nochmal:
                break
            n = len(S.saetze_von(e, SPUR))
            if not r["zurueck"] and n >= BREMSE_SAETZE and len(nochmal) > F.BREMSE_ANTEIL * n:
                r["gebremst"] = f"{len(nochmal)} von {n} Saetzen fallen durch – Ursache suchen, keine Wiederholungen"
                break
            r["zurueck"] += len(nochmal)
            versuche = {t: m.get(f"{SPUR}/{t}")["versuche"] + 1 for t in nochmal}
    except Exception as x:                                     # Hoerbuchspur und fertige Saetze bleiben stehen
        r["abbruch"] = f"{type(x).__name__}: {str(x)[:200]}"
    finally:
        try:
            al.schliessen()
            if hoerer and hasattr(hoerer, "schliessen"):
                hoerer.schliessen()                            # warme Container und Modal-Plaetze frei
        finally:
            m.speichern()
    return r
