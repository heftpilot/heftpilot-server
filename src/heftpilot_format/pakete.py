"""App packages from the contents of a class repo – one build for all.

`tools/bauen.py` in the class repo (from the Markdown) and `heftpilot bauen`
on the server (from the database) call the same `pakete_bauen`, so the app
gets the same lists either way. Standard library only.
"""
import hashlib
import json
import re
import subprocess
import zipfile
from datetime import date
from pathlib import Path

from heftpilot_format.parser import (Bericht, arbeitsblatt_erlaubt, dokument_schluessel,
                                     heft_nr, heftseite_text,
                                     fachname, karte_schluessel, mit_hinweisen,
                                     titel_eintrag, titel_vokabeln, vokabel_reihenfolge,
                                     vokabel_schluessel)


def letzter_commit(root, pfad, heute=None):
    """Date of the last commit touching [pfad] (YYYY-MM-DD), else today.
    safe.directory: the repo may belong to another user (read-only mount
    in a container)."""
    heute = heute or date.today()
    try:
        aus = subprocess.run(
            ["git", "-c", f"safe.directory={root}", "-C", str(root), "log", "-1",
             "--format=%cd", "--date=format:%Y-%m-%d", "--", str(pfad)],
            capture_output=True, text=True, check=True).stdout.strip()
        return aus or heute.isoformat()
    except (OSError, subprocess.CalledProcessError):
        return heute.isoformat()



# „ (Ergänzung)“ marks a question that is not from the notebook – for the
# moderators; the child does not need it on the card (22.11.2026). The key of
# the card is made from the original question, so the progress stays.
_ERGAENZUNG = re.compile(r"\s*\(Ergänzung\)\s*$")


def ohne_ergaenzung(frage):
    return _ERGAENZUNG.sub("", frage)


def quizflow_liste(titel, beschreibung, woerter, subsets=(), medien_dateien=None,
                   fach="", blaetter=(), schluessel=None, datum=None):
    """woerter: (frage, antwort) or a card (frage, antwort, medien, id,
    pruefung). Local media are put into the ZIP as medien/<fach>/<datei>
    ([medien_dateien]). pruefung adds "luecken" (words for the gap
    exercise) and "falsch" (wrong answers for the choice); older app
    versions ignore both.

    Format version 6: [schluessel] (one dict per word: "dokument",
    "schluessel", for vocabulary "richtung" hin|zurueck) gives every card
    the stable keys of the server, so the app keeps the learning progress
    on them; subsets may be (from, to, {"dokument", "titel"}) – a vocabulary
    page is a chapter of its own; [datum] is the newest notebook date of the
    list (the app sorts by it). Older app versions ignore all of it."""
    def eintrag(w, i):
        e = {"word": ohne_ergaenzung(w[0]), "definition": w[1]}
        if schluessel:
            e.update(schluessel[i])
        if len(w) > 4 and w[4]:
            e.update(w[4])
        if len(w) > 2 and (w[2]["vorne"] or w[2]["hinten"]):
            seiten = {}
            for seite in ("vorne", "hinten"):
                liste = []
                for m in w[2][seite]:
                    m = dict(m)
                    if "lokal" in m:
                        pfad = m.pop("lokal")
                        im_zip = f"medien/{fach}/{pfad.name}"
                        if medien_dateien is not None:
                            medien_dateien[im_zip] = pfad
                        m["datei"] = im_zip
                    liste.append(m)
                seiten[seite] = liste
            e["medien"] = seiten
        return e
    liste = {"title": titel, "description": beschreibung,
             "words": [eintrag(w, i) for i, w in enumerate(woerter)],
             "subsets": [{"from": s[0], "to": s[1], **(s[2] if len(s) > 2 else {})}
                         for s in subsets]}
    if datum:
        liste["datum"] = datum
    if blaetter:
        liste["arbeitsblaetter"] = [{k: a[k] for k in ("server", "titel", "quelle")}
                                    for a in blaetter]
    return liste


# ------------------------------------------------- structure for the app
# Katalog format 2 (entwurf-app-gliederung.md, S1): the catalogue names the
# notebooks and topics of each subject, every list its place (`ort`). Without
# a database (bauen.py on the Markdown) it comes from the headers; the server
# passes its own (notebook names, topic ids, order sorted by hand).

KATALOG_FORMAT = 2
_ROEMISCH = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _roemisch(text):
    if not text or any(z not in _ROEMISCH for z in text):
        return None
    wert = 0
    for i, z in enumerate(text):
        n = _ROEMISCH[z]
        wert += -n if i + 1 < len(text) and _ROEMISCH[text[i + 1]] > n else n
    return wert


def thema_sortierung(nummer, name):
    """Natural order of topics: by number part by part (1.2 before 1.10,
    IV before IX), topics without number after them, by name."""
    if not nummer:
        return (1, (), name.lower())
    teile = []
    for teil in str(nummer).split("."):
        r = _roemisch(teil)
        m = re.match(r"^(\d+)(\D*)$", teil)
        teile.append((r, "") if r is not None else
                     ((int(m.group(1)), m.group(2)) if m else (10 ** 6, teil)))
    return (0, tuple(teile), name.lower())


def thema_anzeige(nummer, name):
    return f"{nummer} {name}" if nummer else name


def _kurz(text):
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.lower().replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40] or "thema"


def gliederung_aus_koepfen(root, eintraege):
    """The structure from the headers alone: notebooks by number („Heft n“,
    by page if any file has a page number), topics by number or name within
    their notebook, the order within a topic by page or date."""
    hefte, themen, ort = {}, {}, {}
    gruppen = {}
    for e in eintraege:
        if e["art"] not in ("eintrag", "vokabeln"):
            continue
        k = e["kopf"]
        fach, n = k["fach"], heft_nr(k)
        h = hefte.setdefault(fach, {}).setdefault(
            n, {"nummer": n, "name": f"Heft {n}", "ordnung": "datum"})
        if k.get("heftseite"):
            h["ordnung"] = "seite"
        tid = None
        if k.get("thema"):
            tid = f"t-{fach}-h{n}-{_kurz(k.get('themanummer') or k['thema'])}"
            themen.setdefault(fach, {}).setdefault(tid, {
                "id": tid, "heft": n, "nummer": k.get("themanummer"), "name": k["thema"],
                "anzeige": thema_anzeige(k.get("themanummer"), k["thema"])})
        dok = dokument_schluessel(root, e["datei"])
        gruppen.setdefault((fach, n, tid), []).append(
            (int(k["heftseite"]) if k.get("heftseite") else 0, k.get("datum", ""), dok))
    for (_, _, tid), liste in gruppen.items():
        for i, (_, _, dok) in enumerate(sorted(liste), 1):
            ort[dok] = {"thema": tid, "reihenfolge": i}
    return {
        "hefte": {f: [h[n] for n in sorted(h)] for f, h in hefte.items()},
        "themen": {f: sorted(t.values(), key=lambda t: (t["heft"], thema_sortierung(
            t["nummer"], t["name"]))) for f, t in themen.items()},
        "ort": ort, "hervorgehoben": []}


def _ort(g, dok, kopf):
    o = g["ort"].get(dok, {})
    return {"heft": heft_nr(kopf), "thema": o.get("thema"),
            "reihenfolge": o.get("reihenfolge", 0),
            "heftseite": int(kopf["heftseite"]) if kopf.get("heftseite") else None,
            "datum": kopf.get("datum")}


def teil_titel(kopf):
    """Name of a vocabulary page as a chapter: 'Heft S. 5' or, for words
    from a worksheet, 'Arbeitsblatt 05.10.2026'."""
    if kopf.get("heftseite"):
        return heftseite_text(kopf)
    d = kopf.get("datum", "")
    return f"Arbeitsblatt {d[8:10]}.{d[5:7]}.{d[:4]}" if len(d) == 10 else "Arbeitsblatt"


def _geaendert(root, e, heute) -> str:
    """When entry [e] last changed (YYYY-MM-DD): from the database (`geaendert`,
    the date of its current version), else the last commit of its file."""
    return e.get("geaendert") or letzter_commit(root, e["datei"], heute)


def _de(iso: str) -> str:
    j, m, t = iso.split("-")
    return f"{t}.{m}.{j}"


def pakete_bauen(root, eintraege, ziel, b=None, heute=None, gliederung=None):
    """Build what the app loads from [eintraege] (as `repo_lesen` returns
    them, or rebuilt from the database) into [ziel]/<schuljahr>/<klasse>/:
    heftpilot-import.zip, pakete/<fach>.zip + katalog.json for the content
    server, arbeitsblaetter.tsv (rights, checked before upload), index.json
    and <fach>.json. [root] is the class repo (commit dates, media files).
    [gliederung]: notebooks, topics and order from the server (one class);
    without it they come from the headers (`gliederung_aus_koepfen`).
    „Stand“ of a list and of a package is when its content last changed
    (`_geaendert`), not the day of the build – an unchanged list keeps its
    date and its package its version."""
    root = Path(root)
    heute = heute or date.today()
    klassen = {}
    for e in eintraege:
        k = e["kopf"]
        klassen.setdefault((k["schuljahr"], k["jahrgang"], k["klasse"]), []).append(e)

    for (sj, jg, kl), liste in sorted(klassen.items()):
        ordner = ziel / sj.replace("/", "-") / kl
        ordner.mkdir(parents=True, exist_ok=True)
        listen, faecher, liste_fach, medien_dateien = {}, {}, {}, {}
        stand_von = {}                  # list file → when its content last changed
        blatt_rechte = []
        # worksheets only with rights everyone of the class may have (the
        # same rule as the reading pages); zugang from klasse.md
        zugang = next((e["kopf"].get("zugang", "klasse") for e in liste
                       if e["art"] == "klasse"), "klasse")

        def blaetter_von(e):
            return [a for a in e.get("arbeitsblaetter", ())
                    if arbeitsblatt_erlaubt(a["recht"], zugang)]

        g = gliederung or gliederung_aus_koepfen(root, liste)
        themen_von = {t["id"]: t for ts in g["themen"].values() for t in ts}

        vok = sorted((e for e in liste if e["art"] == "vokabeln"), key=vokabel_reihenfolge)
        for fach in sorted({e["kopf"]["fach"] for e in vok}):
            seiten_alle = [e for e in vok if e["kopf"]["fach"] == fach]
            alle_w = [w for s in seiten_alle for w in s["woerter"]]
            datei_von = {id(w): s["datei"] for s in seiten_alle for w in s["woerter"]}
            # hints over the whole subject (a word on two pages), then the
            # questions go to the list of their page
            fragen = dict(zip((id(w) for w in alle_w),
                              mit_hinweisen(alle_w, b or Bericht(root), datei_von)))
            # one list per notebook and topic (decision 1 of the draft)
            gruppen = {}
            for s in seiten_alle:
                o = _ort(g, dokument_schluessel(root, s["datei"]), s["kopf"])
                gruppen.setdefault((o["heft"], o["thema"]), []).append(s)
            einzeln = len(gruppen) == 1 and next(iter(gruppen)) == (1, None)
            for (heft_n, tid), seiten in gruppen.items():
                hin, zur, subsets, s_hin, s_zur = [], [], [], [], []
                for s in seiten:
                    start = len(hin)
                    dok = dokument_schluessel(root, s["datei"])
                    for w in s["woerter"]:
                        fs_frage, de_frage = fragen[id(w)]
                        hin.append((fs_frage, w["de"]))
                        zur.append((de_frage, w["fs"]))
                        schl = vokabel_schluessel(w["fs"], w["de"])
                        s_hin.append({"dokument": dok, "schluessel": schl, "richtung": "hin"})
                        s_zur.append({"dokument": dok, "schluessel": schl,
                                      "richtung": "zurueck"})
                    subsets.append((start, len(hin) - 1,
                                    {"dokument": dok, "titel": teil_titel(s["kopf"])}))
                vok_datum = max((s["kopf"]["datum"] for s in seiten if s["kopf"].get("datum")),
                                default=None)
                mit_seite = [s["kopf"] for s in seiten if s["kopf"].get("heftseite")]
                blaetter = len(seiten) - len(mit_seite)
                teile = []
                for n in sorted({heft_nr(k) for k in mit_seite}):
                    nummern = [k["heftseite"] for k in mit_seite if heft_nr(k) == n]
                    heft = f"Heft{f' {n}' if n > 1 else ''}"
                    teile.append(f"{heft} S. {nummern[0]}–{nummern[-1]}" if len(nummern) > 1
                                 else f"{heft} S. {nummern[0]}")
                if blaetter:
                    teile.append(f"{blaetter} Arbeitsbl{'att' if blaetter == 1 else 'ätter'}")
                geaendert = max(_geaendert(root, s, heute) for s in seiten)
                beschr = " + ".join(teile) + f" · Stand {_de(geaendert)}"
                thema = themen_von.get(tid)
                zusatz = f": {thema['anzeige']}" if thema else ""
                name = "" if einzeln else (
                    f"-h{heft_n}" + (f"-{_kurz(thema['anzeige'])}" if thema else "-ohne-thema"))
                ort = {"heft": heft_n, "thema": tid,
                       "reihenfolge": min(_ort(g, dokument_schluessel(root, s["datei"]),
                                               s["kopf"])["reihenfolge"] for s in seiten),
                       "heftseite": None, "datum": vok_datum}
                for richtung, woerter, schl, datei in (
                        ("hin", hin, s_hin, f"{fach}{name}-deutsch.json"),
                        ("zurueck", zur, s_zur, f"deutsch-{fach}{name}.json")):
                    listen[datei] = {**quizflow_liste(
                        titel_vokabeln(fach, richtung) + zusatz, beschr, woerter, subsets,
                        schluessel=schl, datum=vok_datum), "art": "vokabeln", "ort": ort}
                    liste_fach[datei] = fach
                    stand_von[datei] = geaendert
            seiten = seiten_alle
            faecher.setdefault(fach, {"fach": fach, "abschnitte": [], "karten": [], "eintraege": []})
            for s in seiten:
                if s["kopf"].get("heftseite"):
                    n = heft_nr(s["kopf"])
                    aid = f"{fach}{f'-h{n}' if n > 1 else ''}-s{int(s['kopf']['heftseite']):02d}"
                    atitel = f"{heftseite_text(s['kopf'])} – {s['kopf']['titel']}"
                else:
                    aid = f"{fach}-{s['datei'].stem}"
                    atitel = f"Arbeitsblatt – {s['kopf']['titel']}"
                faecher[fach]["abschnitte"].append(
                    {"id": aid, "titel": atitel, "datum": s["kopf"].get("datum")})
                for w in s["woerter"]:
                    faecher[fach]["karten"].append(
                        {"id": f"{fach}-" + re.sub(r"[^a-z0-9]+", "-", w["fs"].lower()).strip("-"),
                         "typ": "vokabel", "abschnitt": aid, "vorne": w["fs"],
                         "hinten": [w["de"]], "hinweis": w["hinweis"] or None})

        for e in sorted((e for e in liste if e["art"] == "eintrag"),
                        key=lambda e: (e["kopf"]["fach"], e["kopf"]["datum"])):
            k = e["kopf"]
            eid = f"{k['fach']}-{k['datum']}"
            # two entries of one subject on the same day: name by file
            if f"{eid}.json" in listen or any(x["id"] == eid for x in
                                              faecher.get(k["fach"], {}).get("eintraege", [])):
                eid = f"{k['fach']}-{e['datei'].stem}"
            if e["karten"]:
                liste_fach[f"{eid}.json"] = k["fach"]
                stand_von[f"{eid}.json"] = _geaendert(root, e, heute)
                dok = dokument_schluessel(root, e["datei"])
                listen[f"{eid}.json"] = {**quizflow_liste(
                    titel_eintrag(k["fach"], k["titel"]),
                    f"Stand {_de(stand_von[f'{eid}.json'])}", e["karten"],
                    medien_dateien=medien_dateien, fach=k["fach"],
                    blaetter=blaetter_von(e),
                    schluessel=[{"dokument": dok, "schluessel": karte_schluessel(c[0], c[3])}
                                for c in e["karten"]],
                    datum=k.get("datum")), "art": "eintrag", "ort": _ort(g, dok, k)}
            for a in blaetter_von(e):
                blatt_rechte.append(f"{a['recht']}\t{a['server']}\t{a['titel']}")
            f = faecher.setdefault(k["fach"], {"fach": k["fach"], "abschnitte": [], "karten": [], "eintraege": []})
            f["eintraege"].append({"id": eid, "titel": k["titel"], "datum": k["datum"],
                                   "markdown": re.split(r"\n## (?:Karten|Arbeitsbl)", e["rumpf"])[0].strip()})
            for i, (fr, an, *_) in enumerate(e["karten"], 1):
                f["karten"].append({"id": f"{eid}-f{i}", "typ": "frage", "eintrag": eid,
                                    "vorne": ohne_ergaenzung(fr), "hinten": [an]})

        with zipfile.ZipFile(ordner / "heftpilot-import.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for n, inhalt in listen.items():
                z.writestr(n, json.dumps(inhalt, ensure_ascii=False, indent=1))
            for im_zip, pfad in sorted(medien_dateien.items()):
                z.write(pfad, im_zip)

        # rights of the worksheets, checked by hochladen.sh before upload
        (ordner / "arbeitsblaetter.tsv").write_text(
            "".join(z + "\n" for z in blatt_rechte), encoding="utf-8")

        # one package per subject for the content server, plus the catalogue
        (ordner / "pakete").mkdir(exist_ok=True)
        katalog = {"format": KATALOG_FORMAT, "schuljahr": sj, "jahrgang": int(jg),
                   "klasse": kl, "hervorgehoben": g.get("hervorgehoben", []), "pakete": []}
        if g.get("kontakt"):
            # public contact of the server (added field, older apps ignore it)
            katalog["kontakt"] = g["kontakt"]
        for fach in sorted(set(liste_fach.values())):
            namen = sorted(n for n, f in liste_fach.items() if f == fach)
            texte = {n: json.dumps(listen[n], ensure_ascii=False, indent=1) for n in namen}
            datei = ordner / "pakete" / f"{fach}.zip"
            with zipfile.ZipFile(datei, "w", zipfile.ZIP_DEFLATED) as z:
                for n in namen:
                    z.writestr(n, texte[n])
                for im_zip, pfad in sorted(medien_dateien.items()):
                    if im_zip.startswith(f"medien/{fach}/"):
                        z.write(pfad, im_zip)
            inhalt_hash = hashlib.sha256(
                "".join(texte[n] for n in namen).encode("utf-8")).hexdigest()
            # the newest change among its lists (was: the last commit of the
            # subject folder, which classes in the database no longer have)
            stand = max(stand_von[n] for n in namen)
            daten = datei.read_bytes()
            katalog["pakete"].append({
                "id": fach,
                "titel": fachname(fach),
                # changes whenever the content changes; date for people
                "version": f"{stand}.{inhalt_hash[:8]}",
                "stand": stand,
                "datei": f"pakete/{fach}.zip",
                "groesse": len(daten),
                "sha256": hashlib.sha256(daten).hexdigest(),
                "inhalt": [listen[n]["title"] for n in namen],
                # notebooks and topics that have lists, in the order to show
                "hefte": [h for h in g["hefte"].get(fach, [])
                          if any(listen[n]["ort"]["heft"] == h["nummer"] for n in namen)],
                "themen": [t for t in g["themen"].get(fach, [])
                           if any(listen[n]["ort"]["thema"] == t["id"] for n in namen)],
            })
        (ordner / "katalog.json").write_text(
            json.dumps(katalog, ensure_ascii=False, indent=1), encoding="utf-8")
        for fach, inhalt in faecher.items():
            (ordner / f"{fach}.json").write_text(
                json.dumps(inhalt, ensure_ascii=False, indent=1), encoding="utf-8")
        index = {"erzeugt": heute.isoformat(), "schuljahr": sj,
                 "jahrgang": int(jg), "klasse": kl,
                 "faecher": [{"id": f, "name": fachname(f), "datei": f"{f}.json"}
                             for f in sorted(faecher)]}
        (ordner / "index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{sj} {kl}: {len(listen)} Listen in {ordner.relative_to(ziel.parent) if ziel.parent in ordner.parents else ordner}/heftpilot-import.zip")
        for inhalt in listen.values():
            print(f"  {inhalt['title']}: {len(inhalt['words'])}")
