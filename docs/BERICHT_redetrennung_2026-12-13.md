# Fehlerprotokoll Redetrennung (420 → 430/503 → 510/511)

Stand: 13.12.2026. Schritt 1 (nur geprüft, 0 $). An Werken und Code wurde nichts geändert. Alle Zahlen zählen Sätze, wenn nichts anderes dabeisteht.

## Kurzfassung

1. **Doppelte Sätze im Hörspiel:** 34 gemischte Sätze sind falsch gebaut. In der Endfassung sind 29 davon doppelt oder dreifach zu hören, 1 teilweise, 4 laufen einmal, aber ganz in einer Stimme. Ursache ist ein Fehler in `nachvertonen` ([s503](../pipeline/s503_vertonung_fish.py)).
2. **Falscher Sprecher in Thief of Bagdad:** Rund die Hälfte der Redesätze hat eine andere Figur als der neuere Lauf vom 09.12. (DE 720 von 1406, EN 714 von 1409).
3. **Alte Zuordnung:** In Monte Cristo, Happy Prince und Thief spricht die Figur in einem Teil der Sätze den Begleitsatz mit.
4. **Regelfehler:** Die neue Regel in `redetrennung.py` ist für Monte Cristo noch nicht brauchbar (Einschub, fehlende Zeichen, Rede ohne Schlusszeichen).
5. **Schnittkanten:** Sie liegen fast immer in einer Pause. Bei hochgerechnet unter 1 % liegt ein Wort oder sein Ende auf der falschen Seite.

## Fehler nach Ursache

| Ursache | Christmas Carol DE | Christmas Carol EN | Thief of Bagdad DE | Thief of Bagdad EN | Monte Cristo 1-1 DE | Happy Prince DE |
|---|---:|---:|---:|---:|---:|---:|
| Nachvertonter Mischsatz falsch gebaut (doppelt oder nur eine Stimme) | 5 | 4 | 7 | 18 | 0 | 0 |
| Alte Zuordnung: Begleitsatz ganz oder teilweise in Figurenstimme | 0 | 0 | 26 | 19 | 138 | 39 |
| Alte Zuordnung: Rede beim Erzähler, obwohl Figur besetzt | 0 | 0 | 119 | 113 | 42 | ? |
| Rede beim Erzähler, Figur in 420 nicht erkannt/unbesetzt | 0 | 0 | 198 | 176 | 96 | ? |
| Andere Figur als im Lauf vom 09.12. | ? | ? | 720 | 714 | 133 | ? |
| Regel: Einschub zu kurz oder nicht erkannt | 0 | 0 | 5 | 2 | 98 | 0 |
| Regel: Rede läuft in Erzähltext weiter (Verdacht) | 0 | 0 | 88 | 69 | 41 | ? |
| Regel: Rede ohne Zeichen nicht erkannt | 0 | 0 | 3 | 4 | 64 | 0 |
| Figur ist Statist, spricht als Erzähler (gewollt) | 194 | 191 | 119 | 99 | 6 | 0 |
| Bewusst beim Erzähler (geprüftes Zitat) | 19 | 19 | 0 | 0 | 0 | 0 |
| Ungeklärt (Zitat, Nebenfigur oder Regelfehler) | 0 | 0 | 46 | 48 | 4 | 136 |

- `?` = ohne Vergleichslauf nicht bestimmbar. Vergleichsläufe gibt es nur für Monte Cristo und Thief (`tools/_lektorat_test`).
- Ein Satz kann in mehreren Zeilen stehen.
- Die Einteilung ist automatisch und nur an Stichproben gelesen. Der Vergleichslauf ist selbst kein geprüfter Maßstab.
- Die Regelfehler betreffen eine künftige Neuzuordnung. Im heutigen Audio der drei Altwerke sind sie nicht zu hören.
- Die Summen weichen leicht von der Zählung im Auftrag ab. Den Grund habe ich nicht geprüft.

## 1. Doppelte und dreifache Sätze

**Ursache:** Hört Whisper einen Satz nicht, vertont 503 ihn einzeln neu. Danach bekommt jeder Redeabschnitt die Spanne 0 bis Satzende (`spannen=[… "a": 0.0, "b": dauer …]`). 511 wandelt deshalb den ganzen Satz in die Figurenstimme um und hängt ihn für den Erzähler noch einmal komplett an.

**Nachweis:** Nach Stufe 510 ist das Hörspiel 2,0- bzw. 3,0-mal so lang wie der Hörbuch-Satz. In 33 von 34 Fällen ist die komplette Erzähleraufnahme im Hörspiel wiederzufinden (Korrelation über 0,95), beim 34. Fall `c003_00336_dl` mit 0,87.

**Warum es nicht auffiel:** 511 prüft die Dauer je Abschnitt, nicht je Satz. 520 hört nur drei Sätze je Stimme nach. Stufe 520 hat bei fünf Sätzen einen Teil der Verdopplung zufällig weggeschnitten. Im Hörbuch tritt die Verdopplung nicht auf.

| Werk | Satz | Hörbuch s | Stufe 510 s | Endfassung s | in der Endfassung | Text |
|---|---|---:|---:|---:|---|---|
| Christmas Carol DE | `c001_00462_s` | 1.99 | 3.99 | 3.51 | doppelt | sagte der Geist, „nichtsdestoweniger.“ |
| Christmas Carol DE | `c002_00016_dl` | 6.51 | 19.55 | 17.41 | dreifach | „Nun, es ist unmöglich“, sagte Scrooge, „daß ich einen ganzen Tag und weit in eine andere Nach… |
| Christmas Carol DE | `c003_00336_dl` | 2.05 | 4.13 | 3.40 | doppelt | »Ha, ha!« lachte Scrooges Neffe. |
| Christmas Carol DE | `c003_00481_dl` | 1.63 | 3.27 | 2.89 | doppelt | „Mein Leben auf dieser Erde ist sehr kurz“, erwiderte der Geist. |
| Christmas Carol DE | `c003_00484_dl` | 3.01 | 6.05 | 2.48 | ganzer Satz nur in einer Stimme | „Heute nacht!“ rief Scrooge. |
| Christmas Carol EN | `c002_00042_dl` | 0.45 | 0.93 | 0.93 | doppelt | "Half-past!" said Scrooge. |
| Christmas Carol EN | `c003_00242_dl` | 8.67 | 26.03 | 18.62 | doppelt | "If these shadows remain unaltered by the Future, none other of my race," returned the Ghost, … |
| Christmas Carol EN | `c005_00192_s` | 2.60 | 5.20 | 2.01 | ganzer Satz nur in einer Stimme | "Thank'ee," said Scrooge. |
| Christmas Carol EN | `c005_00262_s` | 5.96 | 11.92 | 9.03 | doppelt | "Hallo!" growled Scrooge, in his accustomed voice, as near as he could feign it. |
| Thief of Bagdad DE | `c003_00141_dl` | 2.44 | 4.88 | 4.51 | doppelt | „Ahee!“ lachte Vogel-des-Unheils. |
| Thief of Bagdad DE | `c007_00042_s` | 8.73 | 17.49 | 16.81 | doppelt | Und wieder lachte der Baum laut und spöttisch: »Ho – ho – ho!« |
| Thief of Bagdad DE | `c007_00043_s` | 7.51 | 15.04 | 5.60 | ganzer Satz nur in einer Stimme | »Ho – ho – ho!« hallte der Verzauberte Garten wider. |
| Thief of Bagdad DE | `c007_00061_dl` | 1.99 | 3.99 | 3.63 | doppelt | »Ho – ho!« spottete der Baum. |
| Thief of Bagdad DE | `c007_00090_s` | 30.82 | 61.66 | 61.16 | doppelt | Noch immer blieb Ahmed so schweigsam wie die Wüste am Mittag und dachte bei sich: »Erwarte Gut… |
| Thief of Bagdad DE | `c008_00063_s` | 3.83 | 7.67 | 3.38 | ganzer Satz nur in einer Stimme | „O Allah!“ betete Ahmed. |
| Thief of Bagdad DE | `c009_00045_s` | 3.86 | 7.74 | 4.83 | teilweise doppelt | Hari Bol!“ rief der Inder. |
| Thief of Bagdad EN | `c001_00129_dl` | 1.81 | 3.65 | 3.26 | doppelt | “You are a thief!” bellowed the merchant. |
| Thief of Bagdad EN | `c001_00178_s` | 10.63 | 31.91 | 24.03 | doppelt | No—no … ” as Tagi Khan was about to break into a flood of bitter protestations—“consider, furt… |
| Thief of Bagdad EN | `c002_00145_dl` | 4.33 | 12.96 | 12.60 | dreifach | Gold—Jewels—purses …” he toyed with the loot—“and this magic rope! |
| Thief of Bagdad EN | `c003_00141_dl` | 1.95 | 3.90 | 3.90 | doppelt | “Ahee!” laughed Bird-of-Evil. |
| Thief of Bagdad EN | `c003_00173_dl` | 2.07 | 4.15 | 3.79 | doppelt | “Heaven-Born!” the fortune-teller had said. |
| Thief of Bagdad EN | `c003_00243_dl` | 1.53 | 3.09 | 2.79 | doppelt | “Heaven-Born!” cried Zemzem. |
| Thief of Bagdad EN | `c003_00310_dl` | 4.00 | 8.01 | 7.67 | doppelt | “No, no!” interrupted the Thief of Bagdad. |
| Thief of Bagdad EN | `c004_00030_dl` | 2.60 | 7.79 | 7.54 | dreifach | “Yes—yes. …” he said—“I love you. …” |
| Thief of Bagdad EN | `c004_00055_dl` | 22.89 | 68.65 | 64.51 | dreifach | “No—no—” he stammered; and, like a thousand lovers since the beginning of Allah’s creation, li… |
| Thief of Bagdad EN | `c004_00321_dl` | 1.46 | 2.94 | 2.71 | doppelt | “Heaven-Born!” she had exclaimed. |
| Thief of Bagdad EN | `c005_00113_s` | 10.13 | 30.45 | 27.49 | dreifach | You see”—talking in a flat, sibilant purr—“it is the magic carpet of Isfahan—the flying carpet… |
| Thief of Bagdad EN | `c005_00125_s` | 10.43 | 20.86 | 20.57 | doppelt | Hai—ho—hee!" he laughed vindictively, triumphantly—“for years it has been in this bazar—for al… |
| Thief of Bagdad EN | `c007_00042_s` | 4.27 | 8.55 | 7.79 | doppelt | And again the tree laughed loudly and mockingly: “Ho—ho—ho!” |
| Thief of Bagdad EN | `c007_00043_s` | 2.18 | 4.38 | 4.03 | doppelt | “Ho—ho—ho!”echoed the Enchanted Garden. |
| Thief of Bagdad EN | `c007_00061_dl` | 1.59 | 3.19 | 2.87 | doppelt | “Ho—ho!” sneered the tree. |
| Thief of Bagdad EN | `c009_00191_dl` | 2.15 | 4.31 | 3.81 | doppelt | “Heaven-Born!” came her sibilant murmur. |
| Thief of Bagdad EN | `c009_00290_dl` | 2.33 | 4.70 | 4.34 | doppelt | “Why—Ahmed!” he exclaimed, rather hurt. |
| Thief of Bagdad EN | `c011_00205_dl` | 1.25 | 2.53 | 2.25 | doppelt | “Where—why—how——” he stammered. |

Dateien: `fassungen/<Sprache>/hoerspiel/<Satz>.wav`, Endfassung in `hoerspiel_final/`.

### Nebenbefund: nachvertonte Clips, die zu kurz für ihren Text sind

Diese Clips sind vermutlich abgeschnitten, und zwar schon im Hörbuch. Maßstab: über 22 Buchstaben je Sekunde nach Abzug der Ränder. Noch nicht angehört.

| Werk | Satz | Dauer s | Buchstaben | Text |
|---|---|---:|---:|---|
| Christmas Carol DE | `c003_00481_dl` | 1.63 | 50 | „Mein Leben auf dieser Erde ist sehr kurz“, erwiderte der Geist. |
| Christmas Carol EN | `c002_00042_dl` | 0.45 | 19 | "Half-past!" said Scrooge. |
| Christmas Carol EN | `c004_00248_dl` | 0.65 | 11 | "Bed-curtains!" |
| Christmas Carol EN | `c004_00252_dl` | 0.59 | 11 | "Bed-curtains!" |
| Thief of Bagdad DE | `c009_00365_s` | 0.93 | 12 | „Juhu-juhu-juhu! |
| Thief of Bagdad EN | `c001_00129_dl` | 1.81 | 31 | “You are a thief!” bellowed the merchant. |
| Thief of Bagdad EN | `c003_00244_dl` | 0.76 | 8 | “Look—look …” |
| Thief of Bagdad EN | `c004_00229_dl` | 0.89 | 24 | Please—please—forgive me—why. …” |
| Thief of Bagdad EN | `c004_00321_dl` | 1.46 | 25 | “Heaven-Born!” she had exclaimed. |
| Thief of Bagdad EN | `c008_00306_s` | 1.01 | 16 | Ah—to travel—travel …” |
| Thief of Bagdad EN | `c009_00092_s` | 1.08 | 16 | Urhum—urhum y'Allah …” |
| Thief of Bagdad EN | `c011_00122_s` | 0.74 | 14 | “Oh—listen—listen! |
| Thief of Bagdad EN | `c011_00205_dl` | 1.25 | 22 | “Where—why—how——” he stammered. |

## 2. Falscher Sprecher

Vergleich der heutigen Zuordnung mit dem Lauf vom 09.12. Namensvarianten sind aufgelöst. In den gelesenen Stichproben passte bei Thief fast immer der neue Lauf zum Text.

### Thief of Bagdad DE: 720 von 1406

| heute → Lauf 09.12. | Sätze | Beispiele |
|---|---:|---|
| Fount-in-the-Forest → Hassan el-Toork | 71 | `c002_00142_dl`, `c002_00143_dl`, `c002_00144_dl` |
| Haroun el-Rashid → Shirzad Kemal-ud-Dowlah | 59 | `c004_00133_dl`, `c004_00134_dl`, `c004_00135_dl` |
| Shirzad Kemal-ud-Dowlah → Cham Sheng | 56 | `c004_00363_dl`, `c004_00364_dl`, `c004_00365_dl` |
| Fount-in-the-Forest → Tree-Man | 42 | `c007_00036_dl`, `c007_00037_dl`, `c007_00038_dl` |
| Zobeid → Hassan el-Toork | 36 | `c002_00186_s`, `c002_00187_s`, `c002_00191_dl` |
| Zobeid → Old Man of the Midnight Sea | 33 | `c008_00104_s`, `c008_00105_s`, `c008_00106_s` |
| Padre Chrysostom → Moslem Priest | 26 | `c002_00130_dl`, `c004_00396_dl`, `c004_00397_dl` |
| Shirzad Kemal-ud-Dowlah → Bhartari-hari Vijramukut | 24 | `c005_00084_dl`, `c005_00087_dl`, `c005_00089_s` |
| Vikramavata → Bhartari-hari Vijramukut | 18 | `c008_00240_s`, `c008_00241_s`, `c008_00242_s` |
| Fount-in-the-Forest → Cham Sheng | 18 | `c009_00123_dl`, `c009_00124_dl`, `c009_00125_dl` |
| Padre Chrysostom → Wise Hermit | 18 | `c009_00290_dl`, `c009_00291_dl`, `c009_00292_dl` |
| Ahmed el-Bagdadi → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani | 17 | `c005_00128_dl`, `c005_00129_dl`, `c005_00132_dl` |
| Zobeid → Yuqluq | 17 | `c007_00314_dl`, `c007_00315_dl`, `c007_00316_dl` |
| Hassan el-Toork → Captain of the Gate Wardens | 15 | `c002_00223_dl`, `c002_00224_dl`, `c002_00232_dl` |
| Shirzad Kemal-ud-Dowlah → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani | 15 | `c005_00101_s`, `c005_00102_dl`, `c005_00106_dl` |

### Thief of Bagdad EN: 714 von 1409

| heute → Lauf 09.12. | Sätze | Beispiele |
|---|---:|---|
| Zobeid → Hassan el-Toork | 73 | `c002_00186_s`, `c002_00187_s`, `c002_00191_dl` |
| Haroun el-Rashid → Shirzad Kemal-ud-Dowlah | 57 | `c004_00133_dl`, `c004_00134_dl`, `c004_00135_dl` |
| Shirzad Kemal-ud-Dowlah → Cham Sheng | 35 | `c007_00130_dl`, `c007_00161_dl`, `c007_00165_dl` |
| Shirzad Kemal-ud-Dowlah → Bhartari-hari Vijramukut | 34 | `c005_00089_s`, `c005_00090_s`, `c005_00091_s` |
| Zobeid → Tree-Man | 33 | `c007_00080_dl`, `c007_00081_dl`, `c007_00082_dl` |
| Zobeid → Old Man of the Midnight Sea | 32 | `c008_00104_s`, `c008_00105_s`, `c008_00106_s` |
| Shirzad Kemal-ud-Dowlah → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani | 31 | `c005_00084_dl`, `c005_00087_dl`, `c008_00341_dl` |
| Padre Chrysostom → Moslem Priest | 27 | `c002_00103_dl`, `c002_00104_dl`, `c002_00105_dl` |
| Fount-in-the-Forest → Wise Hermit | 27 | `c009_00290_dl`, `c009_00291_dl`, `c009_00292_dl` |
| Ahmed el-Bagdadi → Hassan el-Toork | 23 | `c002_00283_dl`, `c003_00125_s`, `c003_00126_s` |
| Fount-in-the-Forest → Cham Sheng | 21 | `c009_00123_dl`, `c009_00124_dl`, `c009_00125_dl` |
| Fount-in-the-Forest → Tree-Man | 20 | `c007_00036_dl`, `c007_00037_dl`, `c007_00038_dl` |
| Ahmed el-Bagdadi → Cham Sheng | 19 | `c004_00363_dl`, `c004_00364_dl`, `c004_00365_dl` |
| Ahmed el-Bagdadi → Bhartari-hari Vijramukut | 18 | `c005_00128_dl`, `c005_00129_dl`, `c005_00132_dl` |
| Hassan el-Toork → Cham Sheng | 17 | `c008_00202_s`, `c009_00028_dl`, `c009_00094_dl` |

### Monte Cristo 1-1 DE: 133 von 1817

| heute → Lauf 09.12. | Sätze | Beispiele |
|---|---:|---|
| Louis XVIII → Le père Dantès | 12 | `c002_00018_dl`, `c002_00025_s`, `c002_00032_dl` |
| Noirtier de Villefort → Gérard de Villefort | 8 | `c010_00016_s`, `c010_00017_s`, `c010_00054_dl` |
| L'abbé Faria → Edmond Dantès | 7 | `c013_00361_dl`, `c013_00363_dl`, `c013_00392_dl` |
| Edmond Dantès → Le père Dantès | 6 | `c002_00082_dl`, `c002_00091_dl`, `c002_00095_dl` |
| Gérard de Villefort → Le gendarme | 6 | `c007_00102_dl`, `c007_00104_dl`, `c007_00106_dl` |
| Gaspard Caderousse → Le père Dantès | 5 | `c002_00157_dl`, `c002_00161_dl`, `c002_00175_dl` |
| Antoine → Le gendarme | 5 | `c007_00026_dl`, `c007_00028_dl`, `c007_00036_dl` |
| Gaspard Caderousse → Danglars | 4 | `c002_00252_dl`, `c002_00264_dl`, `c004_00451_s` |
| Duc de Blacas → Un convive des Saint-Méran | 4 | `c005_00094_dl`, `c005_00095_dl`, `c005_00096_dl` |
| Antoine → Le commissaire de police | 4 | `c006_00013_dl`, `c006_00014_dl`, `c006_00016_dl` |
| Capitaine Leclère → Edmond Dantès | 4 | `c006_00123_dl`, `c006_00125_dl`, `c006_00126_dl` |
| Gérard de Villefort → Le gouverneur du château d'If | 4 | `c012_00138_dl`, `c012_00285_dl`, `c012_00308_dl` |
| Baron Dandré → L'inspecteur général des prisons | 4 | `c012_00306_dl`, `c012_00314_dl`, `c012_00318_dl` |
| Gaspard Caderousse → Edmond Dantès | 3 | `c002_00118_s`, `c015_00260_dl`, `c015_00266_dl` |
| Gaspard Caderousse → Un convive de la Réserve | 3 | `c004_00284_dl`, `c004_00360_dl`, `c004_00362_dl` |

## 3. Regelfehler in `redetrennung.py`

- **Einschub endet am ersten Komma.** „…, sagte Dantès, der die Ungeduld des Reeders sah, hier kommt …“: Der Nebensatz wird Figurenrede.
- **Punkt in Abkürzungen beendet den Einschub.** „antwortete M. Morrel,“ wird hinter „M.“ getrennt.
- **Verbliste zu eng.** Nicht erkannt werden z. B. „nahm Fernand wieder auf“, „machte Caderousse“, „versuchte Fernand zu murmeln“, „riefen sie“.
- **Falsches Schlusszeichen.** Bei `c009_00012_dl` („… lasst sehen!» sagte Louis“) läuft die Rede über den Begleitsatz weiter.
- **Fehlendes Schlusszeichen.** Erzähltext wird zu Rede, z. B. Thief `c001_00138_s`, Monte Cristo `c003_00089_s`.
- **Rede ohne Zeichen** geht ganz an den Erzähler, obwohl der Satz als Dialog markiert ist.

In Monte Cristo hat die alte Zuordnung 388 Einschubsätze geteilt. In 308 davon stimmt die Regel überein, in 80 nicht.

## 4. Schnittkanten

Gemessen sind alle Stellen mit Stimmwechsel außer den nachvertonten Sätzen. „Im Klang“ heißt: An der Kante ist noch Ton (über −30 dB zum lauten Pegel).

| Werk | Satzform | Kanten | im Klang | Pause unter 0,12 s |
|---|---|---:|---:|---:|
| Christmas Carol DE | Satzgrenze | 623 | 1 | 1 |
| Christmas Carol DE | Rede hinten | 39 | 0 | 0 |
| Christmas Carol DE | Rede vorn | 148 | 0 | 0 |
| Christmas Carol DE | gemischt | 12 | 0 | 0 |
| Christmas Carol DE | Einschub (Rede → Erzähler) | 41 | 0 | 0 |
| Christmas Carol DE | Einschub (Erzähler → Rede) | 41 | 0 | 0 |
| Christmas Carol EN | Satzgrenze | 664 | 3 | 3 |
| Christmas Carol EN | Rede hinten | 41 | 0 | 0 |
| Christmas Carol EN | gemischt | 11 | 0 | 0 |
| Christmas Carol EN | Einschub (Rede → Erzähler) | 40 | 1 | 1 |
| Christmas Carol EN | Einschub (Erzähler → Rede) | 40 | 0 | 0 |
| Christmas Carol EN | Rede vorn | 108 | 0 | 0 |
| Thief of Bagdad DE | Satzgrenze | 806 | 12 | 12 |
| Thief of Bagdad DE | Rede vorn | 205 | 9 | 9 |
| Thief of Bagdad DE | Einschub (Rede → Erzähler) | 79 | 2 | 2 |
| Thief of Bagdad DE | Einschub (Erzähler → Rede) | 78 | 0 | 0 |
| Thief of Bagdad DE | Rede hinten | 26 | 0 | 0 |
| Thief of Bagdad DE | gemischt | 13 | 1 | 2 |
| Thief of Bagdad EN | Satzgrenze | 817 | 5 | 7 |
| Thief of Bagdad EN | Rede vorn | 207 | 5 | 6 |
| Thief of Bagdad EN | Einschub (Rede → Erzähler) | 77 | 4 | 4 |
| Thief of Bagdad EN | Einschub (Erzähler → Rede) | 76 | 0 | 0 |
| Thief of Bagdad EN | gemischt | 27 | 2 | 2 |
| Thief of Bagdad EN | Rede hinten | 25 | 0 | 0 |
| Monte Cristo 1-1 DE | Satzgrenze | 1710 | 5 | 20 |
| Monte Cristo 1-1 DE | Einschub (Rede → Erzähler) | 397 | 3 | 18 |
| Monte Cristo 1-1 DE | Einschub (Erzähler → Rede) | 397 | 1 | 26 |
| Monte Cristo 1-1 DE | Rede vorn | 252 | 1 | 3 |
| Monte Cristo 1-1 DE | gemischt | 12 | 0 | 0 |
| Monte Cristo 1-1 DE | Rede hinten | 11 | 0 | 0 |

**Handkorrekturen als Maßstab:** In den von CK korrigierten Blöcken weichen 14 von 384 Kanten ab, jeweils um mehr als 0,2 s (Christmas Carol DE 1 von 29, Thief DE 2 von 87, Thief EN 11 von 268). Die größte Abweichung ist 10,8 s. Diese Blöcke waren schon als fehlerhaft aufgefallen, die Quote gilt also nicht fürs ganze Werk. *The Importance of Being Earnest* ist nicht ausgewertet.

**Happy Prince (Gemini-Gleis):** 89 von 336 Kanten der Erzählerstücke liegen im Klang. Dieses Gleis schneidet in der Mitte zwischen den Nachbarwörtern, ohne eine Pause zu suchen. Ob dabei ein Wort angeschnitten ist, ist noch nicht geprüft.

### Wörter auf der falschen Seite (abgeschlossen: 623 von 623 Kanten gemessen)

MMS_FA legt die Wortzeiten fest. Ein Wort zählt als falsch, wenn seine Mitte jenseits der Kante liegt. MMS_FA kann selbst irren, die Treffer sind noch nicht angehört. Zuerst laufen die auffälligen Kanten, danach die Zufallsstichprobe.

| Werk | Gruppe | gemessen | mit falschem Wort |
|---|---|---:|---:|
| Christmas Carol DE | auffällig | 34 | 0 |
| Christmas Carol DE | Zufall | 75 | 0 |
| Christmas Carol EN | auffällig | 34 | 1 |
| Christmas Carol EN | Zufall | 75 | 0 |
| Monte Cristo 1-1 DE | auffällig | 60 | 3 |
| Monte Cristo 1-1 DE | Zufall | 75 | 0 |
| Thief of Bagdad DE | auffällig | 60 | 6 |
| Thief of Bagdad DE | Zufall | 75 | 0 |
| Thief of Bagdad EN | auffällig | 60 | 8 |
| Thief of Bagdad EN | Zufall | 75 | 1 |

| Werk | Satz | Satzform | falsches Wort | vor der Kante | nach der Kante |
|---|---|---|---|---|---|
| Thief of Bagdad DE | `c003_00120_s` | Rede vorn | allah | Allah——“ | seufzte Ahmed. |
| Thief of Bagdad DE | `c006_00248_s` | Satzgrenze | sicherheit | erfehlte wieder, sprang wieder in Sicherheit. | „Hai!“ |
| Thief of Bagdad DE | `c008_00278_dl` | Satzgrenze | medikaster | „Unwissenschaftlicher Esel!“ | „Medikaster!“ |
| Thief of Bagdad DE | `c008_00316_s` | Rede vorn | weise | „Ganz recht – in gewisser Weise“, | gab der Inder zu, der, seines eigenen Erfolge |
| Thief of Bagdad DE | `c011_00168_dl` | Satzgrenze | mussen | »daß ich Gewalt werde anwenden müssen.« | Er gab den Mongolen einen Befehl. |
| Thief of Bagdad DE | `c011_00174_s` | gemischt | gesprochen | on hatte der Prinz zu dem Teppich gesprochen: | »O magischer fliegender Teppich, trage uns na |
| Thief of Bagdad EN | `c001_00095_s` | Rede vorn | hai | Hai! | laughed the Thief of Bagdad; and the very nex |
| Thief of Bagdad EN | `c001_00145_dl` | Satzgrenze | paradise | late father—may his soul dwell in Paradise!” | “A lie!” |
| Thief of Bagdad EN | `c002_00297_dl` | Satzgrenze | but | “Easily.” | “But—the lions and tigers. …?” |
| Thief of Bagdad EN | `c004_00003_s` | Satzgrenze | making | n outer man—open, rather riotous love making. | “Tell me, Rejoicer of Souls!” |
| Thief of Bagdad EN | `c004_00235_dl` | Satzgrenze | zobeid | I shall be waiting for you until…” | Zobeid repeats: |
| Thief of Bagdad EN | `c004_00366_dl` | Satzgrenze | disguise | will be the pick of my warriors in disguise. | The rarest thing in the world? |
| Thief of Bagdad EN | `c004_00386_dl` | Satzgrenze | fool | Fool!” | But Ahmed did not reply. |
| Thief of Bagdad EN | `c007_00181_dl` | Satzgrenze | but ah | “Indeed, dog! | But—ah”— with a thin, cruel smile— “slow deat |
| Christmas Carol EN | `c004_00299_dl` | Satzgrenze | ha | "Ha, ha!" | laughed the same woman, when old Joe, produci |
| Monte Cristo 1-1 DE | `c004_00250_s` | Einschub (Erzähler → Rede) | der vertrag | sagte Dantès lachend, | „der Vertrag ist fertig: Mercédès hat nichts, |
| Monte Cristo 1-1 DE | `c008_00013_dl` | Satzgrenze | und wohin | es muss sein. | — Und wohin gehen Sie denn? |
| Monte Cristo 1-1 DE | `c008_00119_dl` | Rede vorn | sagte | — Fahrt fort, mein lieber Herzog, | sagte er, indem er sich mit der zufriedenen M |
| Thief of Bagdad EN | `c009_00036_dl` | Einschub (Rede → Erzähler) | ah | “Ah!” | sighed the Indian, |

**Ursache der Treffer:** Meist setzt Whisper das Wortende zu früh und legt es auf den Anfang des nächsten Worts (z. B. „Sicherheit“: Whisper 25,42 s, MMS_FA 25,85 s). Die Kante landet dann im Auslaut.

**Hochrechnung:** rund 40 bis 60 von 7.023 Kanten, also unter 1 %. Grundlage sind die Trefferquoten der auffälligen Kanten und 1 Treffer in 375 Zufallskanten; die Unsicherheit ist entsprechend groß.

## 5. Lücken in den Prüfungen

- **511:** prüft Dauer und Pegelsprung je Abschnitt, aber weder Gesamtdauer noch Wörter.
- **520:** Standard sind drei Sätze je Stimme. Geprüft wird der Text, nicht wer ihn spricht.
- **540:** misst die Stimme über viele Stücke einer Figur. Ein einzelnes falsches Wort geht darin unter.
- **710:** Die App bekommt den Sprecherwechsel anteilig nach Zeichenzahl, nicht nach den echten Schnittzeiten.

## 6. Umbau (Punkte 1 bis 5 am 13.12.2026 im Code umgesetzt, kein Werk neu gebaut)

1. **Doppelte Sätze beheben.** `nachvertonen` schneidet Mischsätze an den Wortzeiten in ihre Abschnitte. 511 hält an, wenn ein Satz deutlich länger oder kürzer wird als seine Vorlage. Danach die 34 Sätze und die 13 zu kurzen Clips reparieren.
2. **Kante genauer setzen.** Das Wortende kommt aus dem späteren Wert von Whisper und MMS_FA, geschnitten wird in der Pause danach. Eine künstliche Pause bei der Vertonung ist nicht nötig: Innerhalb der Sätze fehlt sie fast nie.
3. **Prüfung je Abschnitt nach der VC.** Gehörte Wörter und Gesamtdauer gegen den Solltext, Fehler in Hörliste und Schnitt-Monitor.
4. **Trennregel verbessern.** Nebensätze, Abkürzungen, mehr Verben, Rede ohne Zeichen. Unklare Grenzen schlägt das Modell vor, der Text bleibt zeichengenau, der Satz wird als „prüfen“ markiert.
5. **Feste Abschnitte.** ID und Zeichenposition entstehen in 420 und gelten bis zum Export, damit auch die App den Sprecherwechsel an der echten Schnittzeit zeigt.
6. **VC-Vergleich.** An etwa 10 Sätzen: nur den Abschnitt umwandeln oder den ganzen Satz umwandeln und den Redeteil einsetzen.
7. **Altwerke getrennt entscheiden.** Thief braucht eine neue Sprecherzuordnung, Monte Cristo und Happy Prince eine neue Trennung. Beides erst nach Punkt 4 und nur mit Freigabe.

Punkte 1 bis 5 kosten in der Entwicklung nichts. Reparatur und VC-Vergleich laufen auf Modal; der Preis wird vorher genannt.

## 7. Offen

- Hörproben durch CK: `Claude outputs/redetrennung_hoerproben/hoerproben.html` (15 Stellen, nicht im Git).
- Reparatur der 34 Sätze und 13 kurzen Clips in den Werken, danach VC. Wahl des Testkapitels.
- Punkte 6 und 7.

### Messung nach dem Umbau (trocken, nichts an Werken geändert)

| | vorher | nachher |
|---|---:|---:|
| Wort auf der falschen Seite (488 Kanten) | 16 | 3 |
| Wort angeschnitten (488 Kanten) | 24 | 4 |
| Mischsätze mit falschen Abschnitten | 34 | 6 (Aufnahme unbrauchbar) |
| Zu kurze nachvertonte Clips | 13 | 1 (Aufnahme unbrauchbar) |

- Die 488 Kanten stammen überwiegend aus Verdachtsfällen und sind mit MMS_FA gemessen, das auch die neue Regel benutzt. Die Zahlen zeigen die Wirkung, sind aber keine unabhängige Prüfung.
- Unabhängig sind die 384 Handschnitte von CK: Abweichungen über 0,2 s gehen von 14 auf 11 zurück. Die neue Regel verschiebt dort 3 Kanten, alle näher an den Handschnitt.
- **Berichtigt am Abend:** Zuerst galten alle 34 Sätze und 13 Clips (zusammen 42) als reparierbar. Beim Abhören mit Whisper waren mehrere Schnitte falsch: Fish hatte den Hilfstext oder Teile des Satzes nicht gesprochen, und MMS_FA verteilte die Wörter trotzdem. Jetzt zählt die Trefferquote je Abschnitt. 35 Sätze sind schneidbar, 7 müssen neu gesprochen werden:
  - Christmas Carol DE `c001_00462_s` („sagte der Geist“ fehlt), `c003_00336_dl` (zweimal gesprochen)
  - Thief DE `c007_00042_s`, `c007_00061_dl`; Thief EN `c003_00243_dl`, `c007_00042_s`, `c009_00092_s`
- Christmas Carol: alle 11 Sätze sind neu geschnitten. Die zwei mit unbrauchbarer Nachvertonung waren in der ursprünglichen Blockaufnahme vollständig und kommen jetzt von dort; für Thief ist das noch nicht versucht.

## Anhang: vollständige Satzlisten

### Christmas Carol DE

**Bewusst beim Erzähler: 19**

```text
c001_00044_s c001_00046_s c001_00047_s c001_00049_s c001_00053_s c001_00202_s c001_00385_s c002_00022_s
c002_00036_dl c002_00040_dl c002_00044_dl c002_00048_dl c002_00091_s c002_00241_s c002_00325_s c002_00335_s
c003_00134_s c003_00456_s c005_00152_s
```

**Statisten, die der Erzähler spricht**

- Old Joe (26): c004_00161_dl, c004_00163_s, c004_00164_s, c004_00165_s, c004_00166_s, c004_00167_s, c004_00168_s, c004_00169_s, c004_00170_s, c004_00171_s, c004_00172_s, c004_00227_dl, c004_00228_s, c004_00229_s, c004_00235_s, c004_00236_s, c004_00238_s, c004_00239_s, c004_00246_dl, c004_00254_dl, c004_00261_dl, c004_00262_s, c004_00268_dl, c004_00275_s, c004_00276_s, c004_00286_dl
- The Portly Gentleman (25): c001_00190_dl, c001_00192_dl, c001_00198_dl, c001_00204_dl, c001_00205_s, c001_00206_s, c001_00211_dl, c001_00218_s, c001_00219_s, c001_00220_s, c001_00225_dl, c001_00232_dl, c001_00233_s, c001_00234_s, c001_00235_s, c001_00240_dl, c001_00248_dl, c001_00254_dl, c005_00158_s, c005_00167_dl, c005_00174_s, c005_00175_s, c005_00182_s, c005_00183_s, c005_00189_s
- First Businessman (17): c004_00052_dl, c004_00053_s, c004_00054_s, c004_00059_dl, c004_00065_dl, c004_00071_dl, c004_00073_s, c004_00074_s, c004_00075_s, c004_00079_dl, c004_00080_s, c004_00081_s, c004_00089_dl, c004_00090_s, c004_00091_s, c004_00092_s, c004_00093_s
- Mrs. Dilber (14): c004_00185_dl, c004_00187_dl, c004_00192_dl, c004_00194_dl, c004_00202_dl, c004_00209_dl, c004_00211_dl, c004_00214_s, c004_00215_s, c004_00216_s, c004_00217_s, c004_00218_s, c004_00219_s, c004_00220_s
- Mr. Fezziwig (13): c002_00278_s, c002_00279_s, c002_00280_s, c002_00291_dl, c002_00292_s, c002_00293_s, c002_00294_s, c002_00295_s, c002_00300_dl, c002_00301_s, c002_00302_s, c002_00303_s, c002_00320_s
- The Two Young Cratchits (10): c003_00145_dl, c003_00146_s, c003_00147_s, c003_00157_s, c003_00158_s, c003_00159_dl, c004_00454_s, c004_00455_s, c004_00528_dl, c004_00534_dl
- Scrooge's Niece (10): c003_00352_dl, c003_00364_dl, c003_00365_dl, c003_00373_dl, c003_00384_dl, c003_00394_dl, c003_00395_s, c003_00396_s, c003_00461_s, c003_00462_s
- Fan (9): c002_00220_s, c002_00222_dl, c002_00223_s, c002_00227_dl, c002_00228_s, c002_00229_s, c002_00230_s, c002_00231_s, c002_00232_s
- Caroline's Husband (9): c004_00367_dl, c004_00372_dl, c004_00378_dl, c004_00380_dl, c004_00385_s, c004_00386_s, c004_00390_s, c004_00391_s, c004_00392_s
- The Boy on Christmas Morning (8): c005_00068_dl, c005_00074_dl, c005_00076_dl, c005_00086_dl, c005_00092_dl, c005_00099_dl, c005_00106_dl, c005_00112_dl
- Caroline (7): c004_00364_dl, c004_00365_s, c004_00370_dl, c004_00374_dl, c004_00375_s, c004_00376_s, c004_00388_dl
- Belle's Husband (6): c002_00489_dl, c002_00493_dl, c002_00499_dl, c002_00500_s, c002_00501_s, c002_00502_s
- Peter Cratchit (6): c004_00431_dl, c004_00433_dl, c004_00440_dl, c004_00442_dl, c004_00495_dl, c004_00521_dl
- Fifth Businessman (5): c004_00106_dl, c004_00112_dl, c004_00114_dl, c004_00123_s, c004_00124_s
- Sixth Businessman (5): c004_00109_dl, c004_00116_dl, c004_00118_dl, c004_00120_s, c004_00121_s
- The Plump Sister (4): c003_00447_s, c003_00448_s, c003_00449_s, c003_00453_dl
- Martha Cratchit (3): c003_00143_dl, c003_00151_dl, c003_00286_s
- Fourth Businessman (3): c004_00068_dl, c004_00083_dl, c004_00085_dl
- Belinda Cratchit (3): c004_00444_dl, c004_00518_dl, c004_00519_s
- The Housemaid (3): c005_00208_dl, c005_00213_dl, c005_00214_dl
- Third Businessman (2): c004_00061_dl, c004_00063_dl
- Good-Humoured Fellows (2): c005_00154_s, c005_00155_s
- The Caroler (1): c001_00279_vs
- The Schoolmaster (1): c002_00239_s
- Tiny Tim (1): c003_00229_dl
- Second Businessman (1): c004_00056_dl

### Christmas Carol EN

**Bewusst beim Erzähler: 19**

```text
c001_00044_s c001_00046_s c001_00047_s c001_00049_s c001_00053_s c001_00202_s c001_00385_s c002_00022_s
c002_00036_dl c002_00040_dl c002_00044_dl c002_00048_dl c002_00091_s c002_00241_s c002_00325_s c002_00335_s
c003_00134_s c003_00456_s c005_00152_s
```

**Statisten, die der Erzähler spricht**

- Old Joe (29): c004_00161_dl, c004_00163_s, c004_00164_s, c004_00165_s, c004_00166_s, c004_00167_s, c004_00168_s, c004_00169_s, c004_00170_s, c004_00171_s, c004_00172_s, c004_00227_dl, c004_00228_s, c004_00229_s, c004_00235_s, c004_00236_s, c004_00238_s, c004_00239_s, c004_00246_dl, c004_00254_dl, c004_00261_dl, c004_00262_s, c004_00268_dl, c004_00275_s, c004_00276_s, c004_00286_dl, c004_00301_s, c004_00302_s, c004_00303_s
- The Portly Gentleman (25): c001_00190_dl, c001_00192_dl, c001_00198_dl, c001_00204_dl, c001_00205_s, c001_00206_s, c001_00211_dl, c001_00218_s, c001_00219_s, c001_00220_s, c001_00225_dl, c001_00232_dl, c001_00233_s, c001_00234_s, c001_00235_s, c001_00240_dl, c001_00248_dl, c001_00254_dl, c005_00158_s, c005_00167_dl, c005_00174_s, c005_00175_s, c005_00182_s, c005_00183_s, c005_00189_s
- First Businessman (17): c004_00052_dl, c004_00053_s, c004_00054_s, c004_00059_dl, c004_00065_dl, c004_00071_dl, c004_00073_s, c004_00074_s, c004_00075_s, c004_00079_dl, c004_00080_s, c004_00081_s, c004_00089_dl, c004_00090_s, c004_00091_s, c004_00092_s, c004_00093_s
- Mr. Fezziwig (13): c002_00278_s, c002_00279_s, c002_00280_s, c002_00291_dl, c002_00292_s, c002_00293_s, c002_00294_s, c002_00295_s, c002_00300_dl, c002_00301_s, c002_00302_s, c002_00303_s, c002_00320_s
- The Two Young Cratchits (10): c003_00145_dl, c003_00146_s, c003_00147_s, c003_00157_s, c003_00158_s, c003_00159_dl, c004_00454_s, c004_00455_s, c004_00528_dl, c004_00534_dl
- Scrooge's Niece (10): c003_00346_s, c003_00347_s, c003_00352_dl, c003_00364_dl, c003_00365_dl, c003_00373_dl, c003_00384_dl, c003_00394_dl, c003_00395_s, c003_00396_s
- Fan (9): c002_00220_s, c002_00222_dl, c002_00223_s, c002_00227_dl, c002_00228_s, c002_00229_s, c002_00230_s, c002_00231_s, c002_00232_s
- Caroline's Husband (9): c004_00367_dl, c004_00372_dl, c004_00378_dl, c004_00380_dl, c004_00385_s, c004_00386_s, c004_00390_s, c004_00391_s, c004_00392_s
- The Boy on Christmas Morning (8): c005_00068_dl, c005_00074_dl, c005_00076_dl, c005_00086_dl, c005_00092_dl, c005_00099_dl, c005_00106_dl, c005_00112_dl
- Mrs. Dilber (7): c004_00185_dl, c004_00187_dl, c004_00192_dl, c004_00194_dl, c004_00202_dl, c004_00209_dl, c004_00211_dl
- Caroline (7): c004_00364_dl, c004_00365_s, c004_00370_dl, c004_00374_dl, c004_00375_s, c004_00376_s, c004_00388_dl
- Belle's Husband (6): c002_00489_dl, c002_00493_dl, c002_00499_dl, c002_00500_s, c002_00501_s, c002_00502_s
- Peter Cratchit (6): c004_00431_dl, c004_00433_dl, c004_00440_dl, c004_00442_dl, c004_00495_dl, c004_00521_dl
- Fifth Businessman (5): c004_00106_dl, c004_00112_dl, c004_00114_dl, c004_00123_s, c004_00124_s
- Sixth Businessman (5): c004_00109_dl, c004_00116_dl, c004_00118_dl, c004_00120_s, c004_00121_s
- Belinda Cratchit (4): c003_00143_dl, c004_00444_dl, c004_00518_dl, c004_00519_s
- The Plump Sister (4): c003_00447_s, c003_00448_s, c003_00449_s, c003_00453_dl
- Good-Humoured Fellows (3): c003_00462_s, c005_00154_s, c005_00155_s
- Fourth Businessman (3): c004_00068_dl, c004_00083_dl, c004_00085_dl
- The Housemaid (3): c005_00208_dl, c005_00213_dl, c005_00214_dl
- Martha Cratchit (2): c003_00151_dl, c003_00286_s
- Third Businessman (2): c004_00061_dl, c004_00063_dl
- The Caroler (1): c001_00279_vs
- The Schoolmaster (1): c002_00239_s
- Tiny Tim (1): c003_00229_dl
- Second Businessman (1): c004_00056_dl

### Thief of Bagdad DE

**Alte Zuordnung: Begleitsatz in Figurenstimme: 22**

```text
c002_00339_vs c004_00378_dl c004_00396_dl c004_00406_dl c004_00408_dl c005_00125_s c005_00140_s c005_00209_s
c006_00176_dl c007_00100_s c007_00109_s c007_00118_dl c007_00182_dl c007_00207_dl c008_00315_s c009_00132_dl
c009_00142_dl c009_00155_dl c009_00157_dl c009_00324_dl c009_00330_dl c011_00246_s
```

**Alte Zuordnung: Begleitsatz teilweise bei der Figur: 4**

```text
c001_00135_s c003_00080_dl c007_00372_dl c008_00230_s
```

**Alte Zuordnung: ganze Rede beim Erzähler, Figur besetzt: 117**

```text
c001_00189_s c001_00190_s c001_00191_s c002_00007_vs c002_00019_dl c002_00020_dl c002_00021_dl c002_00030_s
c002_00031_s c002_00032_s c002_00034_s c002_00035_s c002_00036_s c002_00045_dl c002_00047_dl c002_00048_dl
c002_00049_dl c002_00073_s c002_00074_s c002_00075_s c002_00085_s c002_00086_s c005_00202_s c005_00203_s
c006_00028_dl c006_00030_dl c006_00032_dl c006_00033_s c006_00034_s c006_00036_dl c006_00038_dl c006_00039_s
c006_00040_s c006_00041_s c006_00042_s c006_00048_dl c006_00049_s c006_00051_dl c006_00052_s c006_00141_dl
c006_00142_s c006_00143_s c006_00147_dl c006_00148_s c006_00150_dl c006_00152_dl c006_00153_s c006_00154_s
c006_00157_dl c006_00159_dl c006_00160_s c008_00202_s c008_00216_s c009_00078_dl c009_00079_dl c009_00080_dl
c009_00081_dl c009_00116_dl c009_00338_dl c009_00341_dl c010_00135_dl c010_00139_s c010_00140_s c010_00141_s
c010_00179_dl c010_00180_s c010_00181_s c010_00184_s c010_00185_s c010_00186_s c010_00187_s c010_00188_s
c010_00195_dl c010_00196_s c010_00197_s c010_00230_dl c010_00231_s c010_00232_s c010_00233_s c010_00234_s
c010_00235_s c010_00237_s c010_00238_s c010_00239_s c010_00240_s c010_00241_s c010_00242_s c010_00243_s
c010_00244_s c010_00245_s c010_00246_s c010_00247_s c010_00248_s c010_00249_s c010_00250_s c010_00251_s
c010_00252_s c010_00253_s c010_00257_s c010_00258_s c010_00259_s c010_00260_s c010_00261_s c010_00262_s
c010_00263_s c010_00264_s c010_00267_dl c010_00268_s c010_00269_s c010_00270_s c010_00271_s c010_00272_s
c010_00273_s c010_00274_s c010_00275_s c010_00276_s c010_00363_s
```

**Alte Zuordnung: Redeteil beim Erzähler: 2**

```text
c001_00135_s c009_00334_dl
```

**Regel: Einschub zu kurz oder nicht erkannt: 5**

```text
c001_00091_s c001_00095_s c001_00230_s c005_00040_s c006_00113_s
```

**Regel: Rede läuft in Erzähltext weiter (Verdacht): 88**

```text
c001_00096_s c001_00097_s c001_00099_s c001_00100_s c001_00101_s c001_00102_s c001_00136_s c001_00137_s
c001_00138_s c001_00139_s c001_00188_s c001_00232_s c002_00008_s c002_00009_s c002_00327_s c002_00328_s
c002_00329_s c002_00330_s c003_00013_s c003_00045_s c003_00046_s c003_00047_s c003_00211_s c003_00258_s
c005_00009_s c005_00010_s c005_00011_s c005_00012_s c005_00013_s c005_00014_s c005_00015_s c005_00016_s
c005_00017_s c005_00018_s c005_00019_s c005_00020_s c005_00021_s c005_00022_s c005_00023_s c005_00024_s
c005_00025_s c005_00026_s c005_00027_s c005_00028_s c005_00029_s c005_00030_s c005_00031_s c005_00032_s
c005_00033_s c005_00034_s c005_00035_s c005_00036_s c005_00038_s c005_00039_s c005_00041_s c006_00005_s
c006_00006_s c006_00010_s c006_00011_s c006_00012_s c006_00013_s c006_00014_s c006_00017_s c006_00112_s
c006_00116_s c006_00117_s c006_00175_s c008_00192_s c008_00193_s c008_00194_s c008_00195_s c008_00196_s
c009_00248_qt c009_00249_qt c010_00182_s c011_00007_s c011_00008_s c011_00013_s c011_00064_s c011_00065_s
c011_00066_s c011_00067_s c011_00068_s c011_00069_s c011_00070_s c011_00091_s c011_00092_s c011_00093_s
```

**Regel: Rede ohne Zeichen nicht erkannt: 3**

```text
c003_00077_dl c003_00078_dl c003_00079_dl
```

**Figur in 420 nicht erkannt oder unbesetzt: 198**

```text
c001_00006_dl c001_00007_s c001_00008_s c001_00009_s c001_00010_s c001_00011_s c001_00012_s c001_00013_s
c001_00014_s c001_00015_s c001_00016_s c001_00017_s c001_00019_s c001_00020_s c001_00022_s c001_00023_s
c001_00024_s c001_00025_s c001_00047_s c001_00048_s c001_00049_s c001_00050_s c001_00051_s c001_00052_s
c001_00053_s c001_00054_s c001_00055_s c001_00056_s c001_00057_dl c001_00058_s c001_00059_s c001_00060_s
c001_00062_dl c001_00063_dl c001_00064_s c001_00065_s c001_00070_s c001_00071_s c001_00072_s c001_00073_s
c001_00074_s c001_00075_s c001_00077_s c001_00078_s c001_00079_s c001_00081_s c002_00043_dl c002_00056_s
c002_00057_s c002_00058_s c002_00059_s c002_00060_s c002_00061_s c002_00062_s c002_00103_dl c002_00104_dl
c002_00105_dl c002_00106_dl c002_00116_dl c002_00117_dl c003_00180_dl c003_00181_s c003_00182_s c003_00183_s
c003_00184_s c003_00185_s c003_00200_dl c003_00242_dl c003_00267_dl c004_00084_dl c004_00085_dl c004_00086_dl
c004_00244_dl c004_00245_dl c004_00246_dl c004_00391_dl c004_00392_dl c004_00393_dl c005_00207_dl
c006_00018_dl c006_00019_s c006_00020_s c006_00021_s c006_00022_s c006_00023_s c006_00024_s c006_00025_s
c006_00026_s c006_00027_s c006_00031_dl c006_00035_dl c006_00046_s c006_00047_s c006_00050_dl c006_00053_dl
c006_00054_s c006_00055_s c006_00056_s c006_00057_s c006_00062_dl c006_00063_s c006_00064_s c006_00122_s
c006_00123_s c006_00124_s c006_00125_s c006_00126_s c006_00127_s c006_00128_s c006_00130_dl c006_00131_s
c006_00132_s c006_00133_s c006_00134_dl c006_00135_s c006_00146_s c006_00156_dl c006_00161_dl c006_00167_dl
c006_00194_dl c006_00195_s c006_00196_s c006_00197_s c006_00199_s c008_00220_s c008_00221_s c008_00222_s
c008_00226_dl c008_00272_s c008_00274_dl c008_00276_dl c008_00278_dl c009_00057_dl c009_00058_dl c009_00322_dl
c009_00323_dl c009_00365_s c009_00366_s c009_00371_dl c009_00372_dl c009_00373_dl c009_00374_dl c009_00375_dl
c009_00376_dl c009_00377_dl c009_00378_s c009_00379_s c010_00035_dl c010_00064_s c010_00065_s c010_00066_s
c010_00067_s c010_00069_s c010_00070_s c010_00071_s c010_00072_s c010_00073_s c010_00074_s c010_00078_s
c010_00079_s c010_00088_dl c010_00106_dl c010_00107_s c010_00108_s c011_00022_qt c011_00023_qt c011_00024_qt
c011_00025_qt c011_00026_qt c011_00027_qt c011_00028_qt c011_00029_qt c011_00030_qt c011_00031_qt
c011_00032_qt c011_00033_qt c011_00034_qt c011_00035_qt c011_00036_qt c011_00037_qt c011_00038_qt
c011_00039_qt c011_00040_qt c011_00041_qt c011_00042_qt c011_00043_qt c011_00044_qt c011_00045_s c011_00046_s
c011_00047_s c011_00048_s c011_00049_s c011_00050_s c011_00233_s c011_00234_s c011_00238_s c011_00239_s
c011_00258_dl
```

**Ungeklärt: 46**

```text
c001_00002_s c001_00037_s c001_00098_s c001_00187_dl c002_00063_dl c002_00326_s c003_00024_dl c003_00210_s
c003_00212_s c003_00263_dl c005_00004_s c005_00008_dl c005_00037_s c005_00182_s c005_00187_s c005_00199_s
c006_00004_s c006_00007_dl c006_00008_dl c006_00009_dl c006_00015_s c006_00016_s c007_00126_s c007_00135_s
c007_00271_s c008_00189_s c008_00191_s c008_00197_s c009_00052_dl c009_00053_dl c009_00054_dl c009_00055_dl
c009_00059_dl c009_00060_dl c009_00247_qt c009_00250_qt c011_00005_dl c011_00006_s c011_00009_s c011_00011_dl
c011_00012_s c011_00014_s c011_00053_s c011_00054_s c011_00063_s c011_00071_s
```

**Statisten, die der Erzähler spricht**

- Haroun el-Rashid (63): c004_00133_dl, c004_00134_dl, c004_00135_dl, c004_00137_dl, c004_00138_dl, c004_00139_dl, c004_00140_dl, c004_00156_dl, c004_00157_dl, c004_00158_dl, c004_00159_dl, c004_00160_dl, c004_00161_dl, c004_00218_dl, c004_00259_s, c004_00260_s, c004_00264_dl, c004_00265_dl, c004_00266_dl, c004_00268_s, c004_00275_s, c004_00276_s, c004_00277_s, c004_00279_s, c004_00280_s, c004_00281_s, c004_00283_s, c004_00284_s, c004_00334_dl, c004_00335_dl, c004_00340_dl, c009_00082_dl, c009_00086_dl, c009_00087_dl, c009_00088_dl, c009_00099_dl, c009_00100_dl, c009_00115_dl, c009_00136_dl, c009_00137_dl, c009_00149_dl, c009_00160_dl, c009_00171_dl, c009_00172_dl, c009_00176_dl, c009_00203_dl, c009_00204_dl, c009_00206_dl, c009_00212_dl, c009_00213_dl, c009_00215_dl, c009_00219_dl, c011_00088_dl, c011_00089_s, c011_00090_s, c011_00230_dl, c011_00232_dl, c011_00235_s, c011_00236_s, c011_00240_dl, c011_00241_dl, c011_00242_s, c011_00251_dl
- Padre Chrysostom (44): c002_00130_dl, c004_00396_dl, c004_00397_dl, c004_00398_dl, c004_00402_dl, c004_00406_dl, c004_00410_dl, c004_00414_dl, c004_00415_dl, c004_00419_dl, c004_00423_dl, c004_00424_dl, c004_00425_dl, c004_00426_dl, c004_00427_dl, c004_00428_dl, c004_00429_dl, c004_00430_dl, c004_00431_dl, c004_00432_dl, c004_00433_dl, c009_00090_s, c009_00091_s, c009_00092_s, c009_00096_dl, c009_00290_dl, c009_00291_dl, c009_00292_dl, c009_00293_dl, c009_00301_dl, c009_00303_dl, c009_00304_dl, c009_00305_dl, c009_00308_dl, c009_00309_dl, c009_00312_dl, c009_00314_dl, c009_00315_dl, c009_00316_dl, c009_00318_dl, c009_00319_dl, c009_00320_dl, c009_00321_dl, c011_00228_dl
- Asoka Kumar Mitra (5): c006_00145_dl, c006_00149_dl, c006_00162_dl, c006_00166_dl, c008_00392_dl
- Abu’l Hamed el-Andalusi (3): c002_00158_s, c002_00160_s, c002_00161_s
- Johannes Erasmus von Thunichtsgut (2): c009_00102_dl, c009_00104_s
- Henri Toussaint Je-M’en-Moque (2): c009_00103_dl, c009_00105_s

**Andere Figur als im Lauf vom 09.12.: 720**

- Fount-in-the-Forest → Hassan el-Toork (71): c002_00142_dl, c002_00143_dl, c002_00144_dl, c002_00145_dl, c002_00176_dl, c002_00180_dl, c003_00122_dl, c003_00127_s, c003_00128_s, c003_00130_s, c003_00131_s, c003_00132_s, c003_00133_s, c003_00134_s, c003_00135_s, c003_00136_s, c003_00137_s, c003_00138_s, c003_00141_dl, c003_00142_dl, c003_00144_dl, c003_00145_s, c003_00146_s, c003_00147_s, c003_00149_s, c003_00150_s, c003_00151_s, c003_00152_s, c003_00153_s, c003_00154_s, c003_00155_s, c003_00156_s, c003_00157_s, c003_00159_s, c003_00160_s, c003_00161_s, c003_00162_s, c003_00304_dl, c003_00305_s, c003_00306_s, c003_00307_s, c003_00308_s, c003_00309_s, c004_00004_dl, c004_00005_dl, c004_00006_s, c004_00007_s, c004_00008_dl, c004_00009_dl, c004_00010_dl, c004_00011_dl, c004_00015_dl, c004_00016_dl, c004_00017_dl, c004_00166_dl, c004_00170_dl, c004_00174_dl, c004_00175_dl, c004_00176_dl, c004_00374_dl, c004_00375_dl, c004_00376_dl, c004_00377_dl, c004_00378_dl, c004_00379_dl, c004_00380_dl, c004_00384_dl, c004_00385_dl, c004_00386_dl, c011_00217_dl, c011_00218_dl
- Haroun el-Rashid → Shirzad Kemal-ud-Dowlah (59): c004_00133_dl, c004_00134_dl, c004_00135_dl, c004_00137_dl, c004_00138_dl, c004_00139_dl, c004_00140_dl, c004_00156_dl, c004_00157_dl, c004_00158_dl, c004_00159_dl, c004_00160_dl, c004_00161_dl, c004_00218_dl, c004_00259_s, c004_00260_s, c004_00264_dl, c004_00265_dl, c004_00266_dl, c004_00268_s, c004_00275_s, c004_00276_s, c004_00277_s, c004_00279_s, c004_00280_s, c004_00281_s, c004_00283_s, c004_00284_s, c004_00334_dl, c004_00335_dl, c004_00340_dl, c009_00099_dl, c009_00100_dl, c009_00115_dl, c009_00136_dl, c009_00137_dl, c009_00149_dl, c009_00160_dl, c009_00171_dl, c009_00172_dl, c009_00176_dl, c009_00203_dl, c009_00204_dl, c009_00206_dl, c009_00212_dl, c009_00213_dl, c009_00215_dl, c009_00219_dl, c011_00088_dl, c011_00089_s, c011_00090_s, c011_00230_dl, c011_00232_dl, c011_00235_s, c011_00236_s, c011_00240_dl, c011_00241_dl, c011_00242_s, c011_00251_dl
- Shirzad Kemal-ud-Dowlah → Cham Sheng (56): c004_00363_dl, c004_00364_dl, c004_00365_dl, c004_00366_dl, c004_00368_dl, c004_00369_dl, c004_00370_dl, c004_00371_dl, c007_00130_dl, c007_00161_dl, c007_00165_dl, c007_00166_dl, c007_00170_dl, c007_00172_dl, c007_00177_dl, c007_00181_dl, c007_00182_dl, c007_00183_dl, c007_00192_dl, c007_00193_dl, c007_00194_dl, c007_00195_dl, c007_00196_dl, c007_00197_dl, c007_00198_dl, c007_00199_dl, c007_00204_dl, c007_00210_dl, c007_00216_dl, c007_00217_dl, c007_00224_dl, c007_00228_dl, c007_00229_dl, c007_00230_dl, c007_00231_dl, c007_00232_dl, c007_00239_dl, c007_00243_dl, c007_00244_dl, c007_00251_dl, c007_00252_dl, c007_00258_dl, c007_00262_dl, c007_00277_dl, c007_00282_dl, c007_00330_s, c007_00337_dl, c007_00349_dl, c007_00356_s, c007_00362_s, c007_00363_s, c007_00364_s, c007_00365_s, c009_00042_s, c009_00043_s, c009_00048_dl
- Fount-in-the-Forest → Tree-Man (42): c007_00036_dl, c007_00037_dl, c007_00038_dl, c007_00039_dl, c007_00040_dl, c007_00041_dl, c007_00042_s, c007_00043_s, c007_00056_dl, c007_00061_dl, c007_00062_dl, c007_00067_dl, c007_00068_dl, c007_00069_dl, c007_00070_s, c007_00071_s, c007_00072_s, c007_00073_s, c007_00074_s, c007_00075_s, c007_00091_s, c007_00092_s, c007_00093_s, c007_00094_s, c007_00095_s, c007_00096_s, c007_00099_s, c007_00100_s, c007_00101_s, c007_00107_s, c007_00108_s, c007_00109_s, c007_00110_s, c007_00113_dl, c007_00114_dl, c007_00115_dl, c007_00116_dl, c007_00117_dl, c007_00118_dl, c007_00119_dl, c007_00120_dl, c007_00123_dl
- Zobeid → Hassan el-Toork (36): c002_00186_s, c002_00187_s, c002_00191_dl, c002_00198_dl, c002_00203_dl, c002_00265_s, c002_00266_s, c002_00273_s, c002_00274_s, c002_00275_s, c002_00276_s, c002_00295_dl, c002_00299_dl, c002_00305_dl, c003_00084_dl, c003_00086_s, c003_00087_s, c003_00092_dl, c003_00093_s, c003_00094_s, c003_00095_s, c003_00097_s, c003_00098_s, c003_00102_dl, c003_00104_dl, c003_00107_dl, c003_00109_s, c003_00110_s, c003_00111_s, c003_00112_s, c003_00113_s, c003_00114_s, c003_00115_s, c003_00116_s, c003_00117_s, c003_00118_s
- Zobeid → Old Man of the Midnight Sea (33): c008_00104_s, c008_00105_s, c008_00106_s, c008_00107_s, c008_00108_s, c008_00109_s, c008_00110_s, c008_00111_s, c008_00114_s, c008_00115_s, c008_00120_dl, c008_00126_s, c008_00127_s, c008_00131_s, c008_00132_s, c008_00136_s, c008_00137_s, c008_00138_s, c008_00139_s, c008_00140_s, c008_00141_s, c008_00142_s, c008_00143_s, c008_00146_s, c008_00147_s, c008_00148_s, c008_00149_s, c008_00150_s, c008_00151_s, c008_00152_s, c008_00153_s, c008_00156_s, c008_00157_dl
- Padre Chrysostom → Moslem Priest (26): c002_00130_dl, c004_00396_dl, c004_00397_dl, c004_00398_dl, c004_00402_dl, c004_00406_dl, c004_00410_dl, c004_00414_dl, c004_00415_dl, c004_00419_dl, c004_00423_dl, c004_00424_dl, c004_00425_dl, c004_00426_dl, c004_00427_dl, c004_00428_dl, c004_00429_dl, c004_00430_dl, c004_00431_dl, c004_00432_dl, c004_00433_dl, c009_00090_s, c009_00091_s, c009_00092_s, c009_00096_dl, c011_00228_dl
- Shirzad Kemal-ud-Dowlah → Bhartari-hari Vijramukut (24): c005_00084_dl, c005_00087_dl, c005_00089_s, c005_00090_s, c005_00091_s, c005_00092_s, c005_00096_s, c005_00100_s, c006_00083_dl, c006_00084_s, c006_00085_s, c006_00086_s, c006_00170_dl, c006_00172_dl, c006_00173_s, c006_00174_s, c006_00176_dl, c006_00177_s, c006_00178_s, c006_00179_s, c011_00082_s, c011_00085_dl, c011_00086_s, c011_00087_s
- Vikramavata → Bhartari-hari Vijramukut (18): c008_00240_s, c008_00241_s, c008_00242_s, c008_00243_s, c008_00244_s, c008_00245_s, c008_00246_s, c008_00247_s, c008_00248_s, c008_00249_s, c008_00250_s, c008_00251_s, c008_00252_s, c008_00253_s, c008_00254_s, c008_00255_s, c011_00081_s, c011_00255_dl
- Fount-in-the-Forest → Cham Sheng (18): c009_00123_dl, c009_00124_dl, c009_00125_dl, c009_00126_dl, c009_00127_dl, c009_00128_dl, c009_00130_dl, c009_00131_dl, c009_00132_dl, c009_00133_dl, c009_00138_dl, c009_00139_dl, c009_00140_s, c009_00141_s, c009_00142_dl, c009_00143_dl, c009_00144_dl, c009_00154_dl
- Padre Chrysostom → Wise Hermit (18): c009_00290_dl, c009_00291_dl, c009_00292_dl, c009_00293_dl, c009_00301_dl, c009_00303_dl, c009_00304_dl, c009_00305_dl, c009_00308_dl, c009_00309_dl, c009_00312_dl, c009_00314_dl, c009_00315_dl, c009_00316_dl, c009_00318_dl, c009_00319_dl, c009_00320_dl, c009_00321_dl
- Ahmed el-Bagdadi → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (17): c005_00128_dl, c005_00129_dl, c005_00132_dl, c008_00341_dl, c008_00346_dl, c008_00351_dl, c008_00355_dl, c008_00375_dl, c008_00384_dl, c009_00165_dl, c009_00166_dl, c009_00167_dl, c009_00168_dl, c009_00169_dl, c009_00170_dl, c011_00083_s, c011_00084_s
- Zobeid → Yuqluq (17): c007_00314_dl, c007_00315_dl, c007_00316_dl, c007_00317_dl, c007_00318_dl, c007_00321_dl, c007_00322_dl, c007_00323_dl, c007_00324_dl, c007_00325_dl, c007_00334_dl, c007_00335_dl, c007_00339_dl, c007_00340_dl, c007_00341_dl, c007_00342_dl, c007_00343_dl
- Hassan el-Toork → Captain of the Gate Wardens (15): c002_00223_dl, c002_00224_dl, c002_00232_dl, c002_00233_s, c002_00234_s, c002_00235_s, c002_00236_s, c002_00237_s, c002_00238_s, c002_00243_dl, c002_00247_dl, c002_00248_s, c002_00249_s, c002_00250_s, c002_00251_dl
- Shirzad Kemal-ud-Dowlah → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (15): c005_00101_s, c005_00102_dl, c005_00106_dl, c005_00109_dl, c005_00114_dl, c005_00115_dl, c008_00394_dl, c009_00046_s, c009_00047_s, c009_00083_dl, c009_00084_dl, c009_00163_s, c009_00164_s, c009_00179_dl, c011_00254_dl
- Fount-in-the-Forest → Old Man of the Midnight Sea (15): c008_00075_dl, c008_00079_dl, c008_00083_s, c008_00084_s, c008_00085_s, c008_00086_s, c008_00087_s, c008_00088_s, c008_00089_s, c008_00093_s, c008_00094_dl, c008_00096_dl, c008_00101_s, c008_00102_s, c008_00103_s
- Hassan el-Toork → Cham Sheng (15): c009_00094_dl, c009_00095_dl, c009_00097_dl, c009_00098_dl, c009_00101_dl, c009_00107_dl, c009_00108_dl, c009_00109_dl, c009_00117_dl, c009_00118_dl, c009_00119_dl, c009_00120_dl, c009_00121_dl, c009_00180_s, c009_00181_s
- Hakim Ali → Bhartari-hari Vijramukut (14): c008_00316_s, c008_00317_s, c008_00318_s, c008_00321_qt, c008_00322_qt, c008_00323_qt, c008_00324_qt, c008_00325_qt, c008_00326_qt, c008_00327_qt, c008_00328_qt, c008_00329_qt, c008_00330_qt, c008_00331_qt
- Shirzad Kemal-ud-Dowlah → High-Priest of Doorga (13): c006_00108_s, c006_00109_s, c006_00110_s, c006_00111_s, c006_00113_s, c006_00114_s, c006_00115_s, c006_00118_dl, c006_00119_s, c006_00120_s, c006_00121_s, c006_00164_dl, c006_00165_s
- Hassan el-Toork → Captain of the Watch (12): c001_00140_dl, c001_00141_dl, c001_00142_dl, c001_00151_dl, c001_00152_dl, c001_00157_dl, c001_00158_dl, c001_00165_dl, c001_00167_dl, c001_00173_dl, c001_00177_s, c001_00178_s
- Ahmed el-Bagdadi → Cham Sheng (12): c007_00369_dl, c007_00384_dl, c007_00385_dl, c007_00390_dl, c007_00391_dl, c007_00396_dl, c007_00398_dl, c007_00399_dl, c007_00410_dl, c007_00411_dl, c007_00412_dl, c007_00413_dl
- Zobeid → Tree-Man (9): c007_00080_dl, c007_00081_dl, c007_00082_dl, c007_00083_dl, c007_00084_dl, c007_00085_dl, c007_00086_dl, c007_00087_dl, c007_00088_dl
- Zobeid → Ahmed el-Bagdadi (8): c002_00220_dl, c002_00221_dl, c002_00226_dl, c002_00227_dl, c002_00228_dl, c002_00245_dl, c002_00281_dl, c009_00325_dl
- Hassan el-Toork → Persian Soldier (8): c005_00045_s, c005_00046_s, c005_00047_s, c005_00048_s, c005_00049_s, c005_00050_s, c005_00051_s, c005_00052_s
- Bhartari-hari Vijramukut → Vikramavata (8): c008_00360_s, c008_00361_s, c008_00362_s, c008_00363_s, c008_00364_s, c008_00365_s, c008_00366_s, c008_00368_dl
- Bhartari-hari Vijramukut → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (7): c009_00032_dl, c009_00033_dl, c009_00034_dl, c009_00035_dl, c009_00037_dl, c009_00038_dl, c009_00039_dl
- Fount-in-the-Forest → Horse of Winged Imagination (7): c009_00252_dl, c009_00253_dl, c009_00254_dl, c009_00255_dl, c009_00256_dl, c009_00257_dl, c009_00258_dl
- Zobeid → Captain of the Gate Wardens (6): c002_00255_dl, c002_00256_s, c002_00257_s, c002_00258_dl, c002_00259_dl, c002_00260_dl
- Zemzem → Zobeid (6): c003_00261_s, c010_00302_s, c010_00303_s, c011_00148_s, c011_00149_s, c011_00150_s
- Ahmed el-Bagdadi → Yuqluq (6): c007_00367_dl, c007_00374_dl, c007_00375_dl, c007_00376_dl, c007_00377_dl, c007_00378_dl
- Yuqluq → Mongol Gate Sentry (6): c010_00325_dl, c010_00326_dl, c010_00330_dl, c010_00339_dl, c010_00340_s, c010_00341_s
- Zobeid → Porter at the Palace Gate (5): c002_00147_dl, c002_00148_dl, c002_00168_s, c002_00169_s, c002_00170_s
- Zemzem → Fount-in-the-Forest (5): c002_00339_vs, c011_00122_s, c011_00123_s, c011_00124_s, c011_00125_s
- Cham Sheng → First Rug Merchant of Shiraz (5): c005_00053_s, c005_00054_s, c005_00055_s, c005_00056_s, c005_00057_s
- Ahmed el-Bagdadi → Wise Hermit (5): c009_00324_dl, c009_00326_dl, c009_00327_dl, c009_00328_dl, c009_00329_dl
- Zobeid → Wong K’ai (4): c003_00283_s, c003_00284_s, c003_00285_s, c003_00286_s
- Bhartari-hari Vijramukut → Second Rug Merchant of Shiraz (4): c005_00058_s, c005_00059_s, c005_00060_s, c005_00061_s
- Shirzad Kemal-ud-Dowlah → Third Rug Merchant of Shiraz (4): c005_00062_s, c005_00063_s, c005_00064_s, c005_00065_s
- Ahmed el-Bagdadi → Bhartari-hari Vijramukut (4): c006_00209_dl, c006_00211_dl, c006_00213_dl, c008_00388_dl
- Haroun el-Rashid → Zobeid (4): c009_00082_dl, c009_00086_dl, c009_00087_dl, c009_00088_dl
- Zobeid → Wise Hermit (4): c009_00330_dl, c009_00331_dl, c009_00332_s, c009_00333_s
- Ahmed el-Bagdadi → Hassan el-Toork (3): c002_00283_dl, c003_00125_s, c003_00126_s
- Asoka Kumar Mitra → Bhartari-hari Vijramukut (3): c006_00162_dl, c006_00166_dl, c008_00392_dl
- Fount-in-the-Forest → Bhartari-hari Vijramukut (3): c009_00146_dl, c009_00147_dl, c009_00148_dl
- Zemzem → Little Arab Slave Girl in the Garden (3): c011_00225_dl, c011_00226_s, c011_00227_s
- Zobeid → Elderly Arab Disputant (2): c001_00082_s, c001_00084_s
- Ahmed el-Bagdadi → Second Street Disputant (2): c001_00086_s, c001_00087_s
- Ahmed el-Bagdadi → Tagi Kahn (2): c001_00131_dl, c001_00162_s
- Tagi Kahn → Tartar Peddler (2): c001_00217_s, c001_00218_s
- Ahmed el-Bagdadi → Moslem Priest (2): c002_00124_s, c002_00125_s
- Fount-in-the-Forest → Ahmed el-Bagdadi (2): c003_00123_s, c003_00124_s
- Wong K’ai → Cham Sheng (2): c004_00367_dl, c010_00256_dl
- Zobeid → High-Priest of Doorga (2): c006_00169_dl, c006_00198_s
- Yuqluq → Cham Sheng (2): c007_00372_dl, c007_00406_dl
- Johannes Erasmus von Thunichtsgut → Doctor Johannes Erasmus von Thunichtsgut (2): c009_00102_dl, c009_00104_s
- Cham Sheng → Mongol Gate Sentry (2): c011_00205_dl, c011_00206_dl
- Ahmed el-Bagdadi → Elderly Arab Disputant (1): c001_00083_s
- Fount-in-the-Forest / Zobeid → Hassan el-Toork / Porter at the Palace Gate (1): c002_00146_dl
- Zobeid → Zemzem (1): c003_00245_dl
- Zemzem → Palace Guard (1): c004_00307_s
- Fount-in-the-Forest → Therrya (1): c004_00321_dl
- Zobeid → Afghan Slave Girl (1): c005_00044_vs
- Fount-in-the-Forest → First Rug Merchant of Shiraz (1): c005_00066_dl
- Zemzem → Second Rug Merchant of Shiraz (1): c005_00067_dl
- Fount-in-the-Forest → Third Rug Merchant of Shiraz (1): c005_00068_dl
- Zemzem → First Rug Merchant of Shiraz (1): c005_00069_dl
- Ahmed el-Bagdadi → Hakim Ali (1): c005_00158_s
- Zobeid → Bhartari-hari Vijramukut (1): c006_00163_s
- Ahmed el-Bagdadi → Chief Barber of the Prince of Persia (1): c008_00230_s
- Zobeid → Doctor Johannes Erasmus von Thunichtsgut (1): c008_00280_dl
- Hassan el-Toork → M. le docteur Henri Toussaint Je-M’en-Moque (1): c008_00282_dl
- Cham Sheng → Doctor Johannes Erasmus von Thunichtsgut (1): c008_00284_dl
- Bhartari-hari Vijramukut → M. le docteur Henri Toussaint Je-M’en-Moque (1): c008_00286_dl
- Shirzad Kemal-ud-Dowlah → Doctor Johannes Erasmus von Thunichtsgut (1): c008_00288_dl
- Fount-in-the-Forest → M. le docteur Henri Toussaint Je-M’en-Moque (1): c008_00290_dl
- Zemzem → Cham Sheng (1): c008_00298_dl
- Henri Toussaint Je-M’en-Moque → M. le docteur Henri Toussaint Je-M’en-Moque (1): c009_00103_dl
- Henri Toussaint Je-M’en-Moque → Doctor Johannes Erasmus von Thunichtsgut (1): c009_00105_s
- Zobeid → Fount-in-the-Forest (1): c009_00129_dl
- Zobeid → Shirzad Kemal-ud-Dowlah (1): c009_00162_dl
- Hassan el-Toork → Palace Guard (1): c011_00229_dl

### Thief of Bagdad EN

**Alte Zuordnung: Begleitsatz in Figurenstimme: 19**

```text
c002_00258_dl c002_00274_s c002_00295_dl c002_00305_dl c002_00308_s c002_00339_vs c004_00378_dl c006_00176_dl
c007_00100_s c007_00109_s c007_00118_dl c008_00315_s c009_00132_dl c009_00142_dl c009_00155_dl c009_00157_dl
c009_00169_dl c009_00324_dl c009_00330_dl
```

**Alte Zuordnung: ganze Rede beim Erzähler, Figur besetzt: 111**

```text
c001_00169_s c001_00189_s c001_00190_s c001_00191_s c002_00085_s c002_00086_s c003_00162_s c003_00257_s
c004_00272_s c006_00028_dl c006_00030_dl c006_00031_dl c006_00032_dl c006_00033_s c006_00034_s c006_00036_dl
c006_00038_dl c006_00039_s c006_00040_s c006_00041_s c006_00141_dl c006_00142_s c006_00143_s c006_00147_dl
c006_00148_s c006_00150_dl c006_00152_dl c006_00153_s c006_00154_s c006_00157_dl c006_00159_dl c006_00160_s
c007_00182_dl c007_00239_dl c007_00243_dl c007_00244_dl c007_00251_dl c007_00252_dl c007_00258_dl
c007_00262_dl c007_00277_dl c007_00282_dl c007_00340_dl c007_00371_dl c007_00410_dl c008_00216_s c008_00226_dl
c008_00335_qt c009_00005_s c009_00078_dl c009_00079_dl c009_00080_dl c009_00081_dl c009_00082_dl c009_00086_dl
c009_00087_dl c009_00088_dl c010_00135_dl c010_00179_dl c010_00180_s c010_00181_s c010_00184_s c010_00185_s
c010_00186_s c010_00187_s c010_00188_s c010_00195_dl c010_00196_s c010_00197_s c010_00230_dl c010_00231_s
c010_00232_s c010_00233_s c010_00234_s c010_00235_s c010_00237_s c010_00238_s c010_00239_s c010_00240_s
c010_00241_s c010_00242_s c010_00243_s c010_00244_s c010_00245_s c010_00246_s c010_00247_s c010_00248_s
c010_00249_s c010_00250_s c010_00251_s c010_00252_s c010_00253_s c010_00256_dl c010_00258_s c010_00259_s
c010_00260_s c010_00261_s c010_00262_s c010_00263_s c010_00264_s c010_00267_dl c010_00268_s c010_00269_s
c010_00270_s c010_00271_s c010_00272_s c010_00273_s c010_00274_s c010_00275_s c010_00276_s c010_00363_s
```

**Alte Zuordnung: Redeteil beim Erzähler: 2**

```text
c002_00146_dl c005_00125_s
```

**Regel: Einschub zu kurz oder nicht erkannt: 2**

```text
c001_00095_s c002_00043_dl
```

**Regel: Rede läuft in Erzähltext weiter (Verdacht): 69**

```text
c001_00090_s c001_00091_s c001_00093_s c001_00094_s c001_00096_s c001_00097_s c001_00099_s c001_00100_s
c001_00101_s c001_00102_s c001_00103_s c001_00104_s c001_00105_s c001_00188_s c002_00008_s c002_00009_s
c002_00327_s c002_00328_s c002_00329_s c002_00330_s c003_00013_s c003_00045_s c003_00046_s c003_00047_s
c003_00258_s c006_00005_s c006_00006_s c006_00010_s c006_00011_s c006_00012_s c006_00013_s c006_00014_s
c006_00017_s c006_00112_s c006_00116_s c006_00117_s c008_00192_s c008_00193_s c008_00194_s c008_00195_s
c008_00196_s c009_00248_qt c009_00249_qt c011_00024_qt c011_00025_qt c011_00029_qt c011_00030_qt c011_00031_qt
c011_00032_qt c011_00033_qt c011_00034_qt c011_00036_qt c011_00037_qt c011_00038_qt c011_00040_qt
c011_00042_qt c011_00043_qt c011_00044_qt c011_00045_s c011_00064_s c011_00065_s c011_00066_s c011_00067_s
c011_00068_s c011_00069_s c011_00070_s c011_00091_s c011_00092_s c011_00093_s
```

**Regel: Rede ohne Zeichen nicht erkannt: 4**

```text
c003_00077_dl c003_00078_dl c003_00079_dl c003_00080_dl
```

**Figur in 420 nicht erkannt oder unbesetzt: 176**

```text
c001_00006_dl c001_00007_s c001_00008_s c001_00009_s c001_00010_s c001_00011_s c001_00012_s c001_00013_s
c001_00014_s c001_00015_s c001_00016_s c001_00017_s c001_00019_s c001_00020_s c001_00022_s c001_00023_s
c001_00024_s c001_00025_s c001_00047_s c001_00048_s c001_00049_s c001_00050_s c001_00051_s c001_00052_s
c001_00053_s c001_00054_s c001_00055_s c001_00056_s c001_00057_dl c001_00058_s c001_00059_s c001_00060_s
c001_00062_dl c001_00063_dl c001_00064_s c001_00065_s c001_00070_s c001_00071_s c001_00072_s c001_00073_s
c001_00074_s c001_00075_s c001_00077_s c001_00078_s c001_00079_s c001_00081_s c001_00082_s c001_00083_s
c001_00084_s c001_00086_s c001_00087_s c002_00059_s c002_00060_s c002_00061_s c002_00062_s c002_00147_dl
c002_00148_dl c002_00168_s c002_00169_s c002_00170_s c003_00180_dl c003_00181_s c003_00182_s c003_00183_s
c003_00184_s c003_00185_s c003_00200_dl c003_00210_s c003_00211_s c003_00212_s c003_00242_dl c003_00267_dl
c004_00084_dl c004_00085_dl c004_00086_dl c004_00244_dl c004_00245_dl c004_00307_s c004_00391_dl c004_00392_dl
c004_00393_dl c004_00415_dl c005_00207_dl c006_00018_dl c006_00019_s c006_00020_s c006_00021_s c006_00022_s
c006_00023_s c006_00024_s c006_00025_s c006_00026_s c006_00027_s c006_00035_dl c006_00062_dl c006_00063_s
c006_00064_s c006_00108_s c006_00109_s c006_00110_s c006_00111_s c006_00113_s c006_00114_s c006_00115_s
c006_00118_dl c006_00119_s c006_00120_s c006_00121_s c006_00122_s c006_00123_s c006_00124_s c006_00125_s
c006_00126_s c006_00127_s c006_00128_s c006_00130_dl c006_00131_s c006_00132_s c006_00133_s c006_00134_dl
c006_00135_s c006_00146_s c006_00156_dl c006_00161_dl c008_00103_s c008_00220_s c008_00221_s c008_00222_s
c009_00057_dl c009_00058_dl c009_00090_s c009_00091_s c009_00092_s c009_00096_dl c009_00104_s c009_00105_s
c009_00365_s c009_00366_s c009_00371_dl c009_00372_dl c009_00373_dl c009_00374_dl c009_00375_dl c009_00376_dl
c009_00377_dl c009_00378_s c009_00379_s c010_00035_dl c010_00064_s c010_00065_s c010_00066_s c010_00067_s
c010_00069_s c010_00070_s c010_00071_s c010_00072_s c010_00073_s c010_00074_s c010_00078_s c010_00079_s
c010_00088_dl c010_00106_dl c010_00107_s c010_00108_s c010_00139_s c010_00140_s c010_00141_s c011_00046_s
c011_00047_s c011_00048_s c011_00049_s c011_00233_s c011_00234_s c011_00238_s c011_00239_s c011_00258_dl
```

**Ungeklärt: 48**

```text
c001_00002_s c001_00037_s c001_00089_s c001_00092_s c001_00098_s c001_00187_dl c002_00063_dl c002_00326_s
c003_00024_dl c003_00263_dl c005_00008_dl c005_00009_s c005_00037_s c005_00182_s c005_00187_s c005_00199_s
c006_00004_s c006_00007_dl c006_00008_dl c006_00009_dl c006_00015_s c006_00016_s c007_00126_s c007_00135_s
c007_00271_s c008_00189_s c008_00191_s c008_00197_s c009_00052_dl c009_00053_dl c009_00054_dl c009_00055_dl
c009_00059_dl c009_00060_dl c009_00116_dl c009_00247_qt c009_00250_qt c011_00022_qt c011_00023_qt
c011_00026_qt c011_00027_qt c011_00028_qt c011_00035_qt c011_00039_qt c011_00041_qt c011_00050_s c011_00063_s
c011_00071_s
```

**Statisten, die der Erzähler spricht**

- Haroun el-Rashid (58): c004_00133_dl, c004_00134_dl, c004_00135_dl, c004_00137_dl, c004_00138_dl, c004_00139_dl, c004_00140_dl, c004_00156_dl, c004_00157_dl, c004_00158_dl, c004_00159_dl, c004_00160_dl, c004_00161_dl, c004_00218_dl, c004_00246_dl, c004_00259_s, c004_00260_s, c004_00264_dl, c004_00265_dl, c004_00266_dl, c004_00268_s, c004_00275_s, c004_00276_s, c004_00277_s, c004_00279_s, c004_00280_s, c004_00281_s, c004_00283_s, c004_00284_s, c004_00334_dl, c004_00335_dl, c004_00340_dl, c009_00099_dl, c009_00100_dl, c009_00115_dl, c009_00149_dl, c009_00160_dl, c009_00171_dl, c009_00172_dl, c009_00176_dl, c009_00203_dl, c009_00204_dl, c009_00206_dl, c009_00212_dl, c009_00213_dl, c009_00215_dl, c009_00219_dl, c011_00088_dl, c011_00089_s, c011_00090_s, c011_00230_dl, c011_00232_dl, c011_00235_s, c011_00236_s, c011_00240_dl, c011_00241_dl, c011_00242_s, c011_00251_dl
- Padre Chrysostom (29): c002_00103_dl, c002_00104_dl, c002_00105_dl, c002_00106_dl, c002_00116_dl, c002_00117_dl, c002_00130_dl, c004_00396_dl, c004_00397_dl, c004_00398_dl, c004_00402_dl, c004_00406_dl, c004_00410_dl, c004_00414_dl, c004_00419_dl, c004_00423_dl, c004_00424_dl, c004_00425_dl, c004_00426_dl, c004_00427_dl, c004_00428_dl, c004_00429_dl, c004_00430_dl, c004_00431_dl, c004_00432_dl, c004_00433_dl, c008_00276_dl, c008_00284_dl, c011_00228_dl
- Abu’l Hamed el-Andalusi (3): c002_00158_s, c002_00160_s, c002_00161_s
- Johannes Erasmus von Thunichtsgut (3): c008_00274_dl, c008_00282_dl, c009_00102_dl
- Asoka Kumar Mitra (2): c006_00145_dl, c006_00149_dl
- Moses Maimonides (2): c008_00272_s, c008_00280_dl
- Henri Toussaint Je-M’en-Moque (2): c008_00278_dl, c009_00103_dl

**Andere Figur als im Lauf vom 09.12.: 714**

- Zobeid → Hassan el-Toork (73): c002_00186_s, c002_00187_s, c002_00191_dl, c002_00198_dl, c002_00203_dl, c002_00265_s, c002_00266_s, c002_00273_s, c002_00274_s, c002_00275_s, c002_00276_s, c002_00295_dl, c002_00299_dl, c002_00305_dl, c003_00076_dl, c003_00084_dl, c003_00086_s, c003_00087_s, c003_00092_dl, c003_00093_s, c003_00094_s, c003_00102_dl, c003_00104_dl, c003_00107_dl, c003_00109_s, c003_00110_s, c003_00111_s, c003_00112_s, c003_00113_s, c003_00114_s, c003_00115_s, c003_00116_s, c003_00117_s, c003_00118_s, c003_00122_dl, c003_00128_s, c003_00130_s, c003_00131_s, c003_00132_s, c003_00133_s, c003_00134_s, c003_00135_s, c003_00136_s, c003_00137_s, c003_00138_s, c003_00141_dl, c003_00142_dl, c003_00144_dl, c003_00145_s, c003_00146_s, c003_00147_s, c003_00149_s, c003_00150_s, c003_00151_s, c003_00152_s, c003_00153_s, c003_00154_s, c003_00155_s, c003_00156_s, c003_00157_s, c003_00159_s, c003_00160_s, c003_00161_s, c004_00374_dl, c004_00375_dl, c004_00376_dl, c004_00377_dl, c004_00378_dl, c004_00379_dl, c004_00380_dl, c004_00384_dl, c004_00385_dl, c004_00386_dl
- Haroun el-Rashid → Shirzad Kemal-ud-Dowlah (57): c004_00133_dl, c004_00134_dl, c004_00135_dl, c004_00137_dl, c004_00138_dl, c004_00139_dl, c004_00140_dl, c004_00156_dl, c004_00157_dl, c004_00158_dl, c004_00159_dl, c004_00160_dl, c004_00161_dl, c004_00218_dl, c004_00259_s, c004_00260_s, c004_00264_dl, c004_00265_dl, c004_00266_dl, c004_00268_s, c004_00275_s, c004_00276_s, c004_00277_s, c004_00279_s, c004_00280_s, c004_00281_s, c004_00283_s, c004_00284_s, c004_00334_dl, c004_00335_dl, c004_00340_dl, c009_00099_dl, c009_00100_dl, c009_00115_dl, c009_00149_dl, c009_00160_dl, c009_00171_dl, c009_00172_dl, c009_00176_dl, c009_00203_dl, c009_00204_dl, c009_00206_dl, c009_00212_dl, c009_00213_dl, c009_00215_dl, c009_00219_dl, c011_00088_dl, c011_00089_s, c011_00090_s, c011_00230_dl, c011_00232_dl, c011_00235_s, c011_00236_s, c011_00240_dl, c011_00241_dl, c011_00242_s, c011_00251_dl
- Shirzad Kemal-ud-Dowlah → Cham Sheng (35): c007_00130_dl, c007_00161_dl, c007_00165_dl, c007_00166_dl, c007_00170_dl, c007_00172_dl, c007_00177_dl, c007_00181_dl, c007_00183_dl, c007_00192_dl, c007_00193_dl, c007_00194_dl, c007_00195_dl, c007_00196_dl, c007_00197_dl, c007_00198_dl, c007_00199_dl, c007_00204_dl, c007_00210_dl, c007_00216_dl, c007_00217_dl, c007_00224_dl, c007_00228_dl, c007_00229_dl, c007_00230_dl, c007_00231_dl, c007_00232_dl, c007_00330_s, c007_00337_dl, c007_00349_dl, c007_00356_s, c007_00362_s, c007_00363_s, c007_00364_s, c007_00365_s
- Shirzad Kemal-ud-Dowlah → Bhartari-hari Vijramukut (34): c005_00089_s, c005_00090_s, c005_00091_s, c005_00092_s, c005_00096_s, c005_00100_s, c005_00101_s, c005_00102_dl, c005_00106_dl, c005_00109_dl, c005_00114_dl, c005_00115_dl, c006_00042_s, c006_00048_dl, c006_00049_s, c006_00051_dl, c006_00052_s, c008_00240_s, c008_00241_s, c008_00242_s, c008_00243_s, c008_00244_s, c008_00245_s, c008_00246_s, c008_00247_s, c008_00248_s, c008_00249_s, c008_00250_s, c008_00251_s, c008_00252_s, c008_00253_s, c008_00254_s, c008_00255_s, c008_00388_dl
- Zobeid → Tree-Man (33): c007_00080_dl, c007_00081_dl, c007_00082_dl, c007_00083_dl, c007_00084_dl, c007_00085_dl, c007_00086_dl, c007_00087_dl, c007_00088_dl, c007_00091_s, c007_00092_s, c007_00093_s, c007_00094_s, c007_00095_s, c007_00096_s, c007_00097_s, c007_00098_s, c007_00099_s, c007_00100_s, c007_00101_s, c007_00107_s, c007_00108_s, c007_00109_s, c007_00110_s, c007_00113_dl, c007_00114_dl, c007_00115_dl, c007_00116_dl, c007_00117_dl, c007_00118_dl, c007_00119_dl, c007_00120_dl, c007_00123_dl
- Zobeid → Old Man of the Midnight Sea (32): c008_00104_s, c008_00105_s, c008_00106_s, c008_00107_s, c008_00108_s, c008_00109_s, c008_00110_s, c008_00114_s, c008_00115_s, c008_00120_dl, c008_00126_s, c008_00127_s, c008_00131_s, c008_00132_s, c008_00136_s, c008_00137_s, c008_00138_s, c008_00139_s, c008_00140_s, c008_00141_s, c008_00142_s, c008_00143_s, c008_00146_s, c008_00147_s, c008_00148_s, c008_00149_s, c008_00150_s, c008_00151_s, c008_00152_s, c008_00153_s, c008_00156_s, c008_00157_dl
- Shirzad Kemal-ud-Dowlah → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (31): c005_00084_dl, c005_00087_dl, c008_00341_dl, c008_00346_dl, c008_00351_dl, c008_00355_dl, c008_00375_dl, c008_00384_dl, c008_00394_dl, c009_00032_dl, c009_00033_dl, c009_00034_dl, c009_00035_dl, c009_00037_dl, c009_00038_dl, c009_00039_dl, c009_00046_s, c009_00047_s, c009_00083_dl, c009_00084_dl, c009_00163_s, c009_00164_s, c009_00165_dl, c009_00166_dl, c009_00167_dl, c009_00168_dl, c009_00169_dl, c009_00179_dl, c011_00083_s, c011_00084_s, c011_00254_dl
- Padre Chrysostom → Moslem Priest (27): c002_00103_dl, c002_00104_dl, c002_00105_dl, c002_00106_dl, c002_00116_dl, c002_00117_dl, c002_00130_dl, c004_00396_dl, c004_00397_dl, c004_00398_dl, c004_00402_dl, c004_00406_dl, c004_00410_dl, c004_00414_dl, c004_00419_dl, c004_00423_dl, c004_00424_dl, c004_00425_dl, c004_00426_dl, c004_00427_dl, c004_00428_dl, c004_00429_dl, c004_00430_dl, c004_00431_dl, c004_00432_dl, c004_00433_dl, c011_00228_dl
- Fount-in-the-Forest → Wise Hermit (27): c009_00290_dl, c009_00291_dl, c009_00292_dl, c009_00293_dl, c009_00301_dl, c009_00303_dl, c009_00304_dl, c009_00305_dl, c009_00308_dl, c009_00309_dl, c009_00312_dl, c009_00314_dl, c009_00315_dl, c009_00316_dl, c009_00318_dl, c009_00319_dl, c009_00320_dl, c009_00321_dl, c009_00324_dl, c009_00326_dl, c009_00327_dl, c009_00328_dl, c009_00329_dl, c009_00330_dl, c009_00331_dl, c009_00332_s, c009_00333_s
- Ahmed el-Bagdadi → Hassan el-Toork (23): c002_00283_dl, c003_00125_s, c003_00126_s, c003_00127_s, c003_00304_dl, c003_00305_s, c003_00306_s, c003_00307_s, c003_00308_s, c003_00309_s, c004_00004_dl, c004_00005_dl, c004_00006_s, c004_00007_s, c004_00008_dl, c004_00009_dl, c004_00010_dl, c004_00011_dl, c004_00015_dl, c004_00016_dl, c004_00017_dl, c007_00050_s, c007_00051_s
- Fount-in-the-Forest → Cham Sheng (21): c009_00123_dl, c009_00124_dl, c009_00125_dl, c009_00126_dl, c009_00127_dl, c009_00128_dl, c009_00130_dl, c009_00131_dl, c009_00132_dl, c009_00133_dl, c009_00138_dl, c009_00139_dl, c009_00140_s, c009_00141_s, c009_00142_dl, c009_00143_dl, c009_00144_dl, c009_00146_dl, c009_00147_dl, c009_00148_dl, c009_00154_dl
- Fount-in-the-Forest → Tree-Man (20): c007_00036_dl, c007_00037_dl, c007_00038_dl, c007_00039_dl, c007_00040_dl, c007_00041_dl, c007_00042_s, c007_00043_s, c007_00056_dl, c007_00061_dl, c007_00062_dl, c007_00067_dl, c007_00068_dl, c007_00069_dl, c007_00070_s, c007_00071_s, c007_00072_s, c007_00073_s, c007_00074_s, c007_00075_s
- Ahmed el-Bagdadi → Cham Sheng (19): c004_00363_dl, c004_00364_dl, c004_00365_dl, c004_00366_dl, c004_00368_dl, c004_00369_dl, c004_00370_dl, c004_00371_dl, c007_00369_dl, c007_00384_dl, c007_00385_dl, c007_00390_dl, c007_00391_dl, c007_00396_dl, c007_00398_dl, c007_00399_dl, c007_00411_dl, c007_00412_dl, c007_00413_dl
- Ahmed el-Bagdadi → Bhartari-hari Vijramukut (18): c005_00128_dl, c005_00129_dl, c005_00132_dl, c006_00083_dl, c006_00084_s, c006_00085_s, c006_00086_s, c006_00170_dl, c006_00172_dl, c006_00173_s, c006_00174_s, c006_00176_dl, c006_00177_s, c006_00178_s, c006_00179_s, c006_00209_dl, c006_00211_dl, c006_00213_dl
- Hassan el-Toork → Cham Sheng (17): c008_00202_s, c009_00028_dl, c009_00094_dl, c009_00095_dl, c009_00097_dl, c009_00098_dl, c009_00101_dl, c009_00107_dl, c009_00108_dl, c009_00109_dl, c009_00117_dl, c009_00118_dl, c009_00119_dl, c009_00120_dl, c009_00121_dl, c009_00180_s, c009_00181_s
- Vikramavata → Bhartari-hari Vijramukut (16): c008_00337_s, c008_00338_s, c008_00339_s, c008_00343_s, c008_00344_s, c008_00348_s, c008_00349_dl, c008_00353_dl, c008_00357_dl, c008_00359_s, c008_00360_s, c008_00381_s, c008_00382_s, c008_00392_dl, c011_00081_s, c011_00255_dl
- Hassan el-Toork → Captain of the Gate Wardens (15): c002_00223_dl, c002_00224_dl, c002_00232_dl, c002_00233_s, c002_00234_s, c002_00235_s, c002_00236_s, c002_00237_s, c002_00238_s, c002_00243_dl, c002_00247_dl, c002_00248_s, c002_00249_s, c002_00250_s, c002_00251_dl
- Bhartari-hari Vijramukut → Vikramavata (14): c002_00007_vs, c002_00019_dl, c002_00020_dl, c002_00021_dl, c002_00030_s, c002_00031_s, c002_00032_s, c002_00034_s, c002_00035_s, c002_00036_s, c002_00045_dl, c002_00073_s, c002_00074_s, c002_00075_s
- Fount-in-the-Forest → Old Man of the Midnight Sea (14): c008_00075_dl, c008_00079_dl, c008_00083_s, c008_00084_s, c008_00085_s, c008_00086_s, c008_00087_s, c008_00088_s, c008_00089_s, c008_00093_s, c008_00094_dl, c008_00096_dl, c008_00101_s, c008_00102_s
- Zobeid → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (14): c008_00300_s, c008_00301_s, c008_00303_s, c008_00304_s, c008_00305_s, c008_00306_s, c008_00308_s, c008_00309_s, c008_00310_s, c008_00311_s, c008_00312_s, c008_00313_s, c008_00314_s, c008_00315_s
- Fount-in-the-Forest → Hassan el-Toork (13): c002_00142_dl, c002_00143_dl, c002_00144_dl, c002_00145_dl, c002_00176_dl, c002_00180_dl, c004_00166_dl, c004_00170_dl, c004_00174_dl, c004_00175_dl, c004_00176_dl, c011_00217_dl, c011_00218_dl
- Hakim Ali → Ahmed el-Bagdadi (9): c005_00134_s, c005_00135_s, c005_00136_s, c005_00137_s, c005_00138_s, c005_00139_s, c005_00140_s, c005_00141_s, c005_00142_s
- Hassan el-Toork → Persian Soldier (8): c005_00045_s, c005_00046_s, c005_00047_s, c005_00048_s, c005_00049_s, c005_00050_s, c005_00051_s, c005_00052_s
- Bhartari-hari Vijramukut → Swami Haridat Rashiq Lall (8): c006_00046_s, c006_00047_s, c006_00050_dl, c006_00053_dl, c006_00054_s, c006_00055_s, c006_00056_s, c006_00057_s
- Hassan el-Toork → Captain of the Watch (7): c001_00140_dl, c001_00141_dl, c001_00142_dl, c001_00151_dl, c001_00152_dl, c001_00157_dl, c001_00158_dl
- Zobeid → High-Priest of Doorga (7): c006_00167_dl, c006_00169_dl, c006_00194_dl, c006_00195_s, c006_00196_s, c006_00197_s, c006_00198_s
- Fount-in-the-Forest → Horse of Winged Imagination (7): c009_00252_dl, c009_00253_dl, c009_00254_dl, c009_00255_dl, c009_00256_dl, c009_00257_dl, c009_00258_dl
- Ahmed el-Bagdadi → Captain of the Gate Wardens (6): c002_00255_dl, c002_00256_s, c002_00257_s, c002_00258_dl, c002_00259_dl, c002_00260_dl
- Zobeid → Ahmed el-Bagdadi (6): c002_00281_dl, c003_00095_s, c003_00097_s, c003_00098_s, c003_00123_s, c003_00124_s
- Zobeid → Zemzem (6): c003_00245_dl, c009_00242_dl, c009_00243_dl, c009_00244_dl, c010_00306_s, c010_00307_s
- Ahmed el-Bagdadi → Yuqluq (6): c007_00367_dl, c007_00374_dl, c007_00375_dl, c007_00376_dl, c007_00377_dl, c007_00378_dl
- Hassan el-Toork → Mongol Gate Sentry (6): c010_00325_dl, c010_00326_dl, c010_00330_dl, c010_00339_dl, c010_00340_s, c010_00341_s
- Zobeid → Fount-in-the-Forest (5): c002_00339_vs, c011_00122_s, c011_00123_s, c011_00124_s, c011_00125_s
- Ahmed el-Bagdadi → First Rug Merchant of Shiraz (5): c005_00053_s, c005_00054_s, c005_00055_s, c005_00056_s, c005_00057_s
- Hassan el-Toork → Third Rug Merchant of Shiraz (5): c005_00062_s, c005_00063_s, c005_00064_s, c005_00065_s, c005_00068_dl
- Zobeid → Wong K’ai (4): c003_00283_s, c003_00284_s, c003_00285_s, c003_00286_s
- Zobeid → Second Rug Merchant of Shiraz (4): c005_00058_s, c005_00059_s, c005_00060_s, c005_00061_s
- Zobeid → Bhartari-hari Vijramukut (4): c006_00162_dl, c006_00163_s, c006_00166_dl, c006_00199_s
- Zobeid → Cham Sheng (4): c009_00042_s, c009_00043_s, c009_00048_dl, c011_00163_s
- Zemzem → Zobeid (4): c010_00303_s, c011_00148_s, c011_00149_s, c011_00150_s
- Shirzad Kemal-ud-Dowlah → Captain of the Watch (3): c001_00165_dl, c001_00167_dl, c001_00173_dl
- Hakim Ali → Muezzin (3): c002_00056_s, c002_00057_s, c002_00058_s
- Zobeid → Shirzad Kemal-ud-Dowlah (3): c009_00136_dl, c009_00137_dl, c009_00162_dl
- Zemzem → Little Arab Slave Girl in the Garden (3): c011_00225_dl, c011_00226_s, c011_00227_s
- Ahmed el-Bagdadi → Tagi Kahn (2): c001_00131_dl, c001_00164_s
- Hassan el-Toork → Tartar Peddler (2): c001_00217_s, c001_00218_s
- Shirzad Kemal-ud-Dowlah → Ahmed el-Bagdadi (2): c005_00042_dl, c009_00170_dl
- Ahmed el-Bagdadi → Third Rug Merchant of Shiraz (2): c005_00066_dl, c005_00069_dl
- Ahmed el-Bagdadi → High-Priest of Doorga (2): c006_00164_dl, c006_00165_s
- Moses Maimonides → Doctor Johannes Erasmus von Thunichtsgut (2): c008_00272_s, c008_00280_dl
- Johannes Erasmus von Thunichtsgut → M. le docteur Henri Toussaint Je-M’en-Moque (2): c008_00274_dl, c008_00282_dl
- Padre Chrysostom → Doctor Johannes Erasmus von Thunichtsgut (2): c008_00276_dl, c008_00284_dl
- Henri Toussaint Je-M’en-Moque → M. le docteur Henri Toussaint Je-M’en-Moque (2): c008_00278_dl, c009_00103_dl
- Zobeid → M. le docteur Henri Toussaint Je-M’en-Moque (2): c008_00286_dl, c008_00290_dl
- Ahmed el-Bagdadi → Wise Hermit (2): c009_00322_dl, c009_00323_dl
- Cham Sheng → Mongol Gate Sentry (2): c011_00205_dl, c011_00206_dl
- Tagi Kahn → Ahmed el-Bagdadi (1): c001_00132_dl
- Zemzem → Nubian Cook (1): c002_00043_dl
- Fount-in-the-Forest → Hassan el-Toork / Porter at the Palace Gate (1): c002_00146_dl
- Haroun el-Rashid → Palace Guard (1): c004_00246_dl
- Wong K’ai → Cham Sheng (1): c004_00367_dl
- Ahmed el-Bagdadi → Khalaf Mansur Nasir-ud-din Nadir Khan Kuli Khan Durani (1): c005_00004_s
- Zemzem → Afghan Slave Girl (1): c005_00044_vs
- Zobeid → Third Rug Merchant of Shiraz (1): c005_00067_dl
- Ahmed el-Bagdadi → Old Man of the Midnight Sea (1): c008_00111_s
- Ahmed el-Bagdadi → Doctor Johannes Erasmus von Thunichtsgut (1): c008_00288_dl
- Johannes Erasmus von Thunichtsgut → Doctor Johannes Erasmus von Thunichtsgut (1): c009_00102_dl
- Ahmed el-Bagdadi → Moslem Priest (1): c009_00364_dl
- Ahmed el-Bagdadi → Zobeid (1): c010_00304_s
- Hassan el-Toork → Palace Guard (1): c011_00229_dl

### Monte Cristo 1-1 DE

**Alte Zuordnung: Begleitsatz in Figurenstimme: 123**

```text
c001_00021_dl c001_00023_dl c001_00025_dl c001_00029_dl c001_00039_dl c001_00046_dl c001_00061_dl
c001_00069_dl c001_00077_dl c001_00094_dl c001_00103_dl c001_00105_dl c001_00166_dl c001_00168_dl
c001_00192_dl c001_00196_dl c001_00200_dl c001_00212_dl c001_00222_dl c003_00020_dl c003_00025_dl
c003_00028_dl c003_00139_dl c003_00179_dl c003_00180_dl c004_00045_s c004_00052_s c004_00054_dl c004_00055_dl
c004_00056_s c004_00058_dl c004_00059_s c004_00065_dl c004_00068_s c004_00069_s c004_00070_dl c004_00075_s
c004_00079_dl c004_00080_dl c004_00081_dl c004_00082_dl c005_00122_dl c005_00123_dl c005_00128_dl
c005_00129_dl c005_00131_dl c005_00132_dl c005_00134_dl c005_00139_dl c005_00141_dl c005_00142_dl
c005_00143_dl c005_00144_dl c005_00146_dl c005_00147_dl c005_00149_dl c005_00151_dl c005_00154_dl
c005_00155_dl c005_00156_dl c005_00157_dl c006_00227_dl c006_00232_dl c007_00102_dl c008_00050_dl
c008_00124_dl c008_00130_dl c008_00131_dl c008_00132_dl c008_00138_dl c008_00141_dl c008_00142_dl
c008_00143_dl c008_00145_dl c008_00149_dl c008_00152_dl c008_00154_dl c008_00158_dl c008_00159_dl
c009_00006_dl c009_00021_dl c009_00036_s c009_00043_dl c009_00045_dl c009_00047_dl c009_00049_dl c009_00051_dl
c009_00091_s c009_00094_dl c009_00096_dl c009_00106_dl c009_00115_s c009_00120_s c009_00121_s c009_00123_s
c009_00129_dl c009_00133_dl c009_00135_dl c009_00137_dl c009_00139_dl c009_00143_s c009_00167_dl c009_00176_dl
c009_00186_dl c009_00192_dl c009_00194_s c009_00199_dl c009_00203_dl c009_00205_s c009_00208_dl c009_00221_dl
c011_00169_dl c013_00055_s c013_00116_s c013_00157_dl c015_00025_dl c015_00036_dl c015_00049_dl c015_00342_dl
c015_00359_dl c015_00367_dl c015_00379_dl c015_00387_dl
```

**Alte Zuordnung: Begleitsatz teilweise bei der Figur: 15**

```text
c001_00110_s c002_00138_s c003_00118_dl c004_00109_qt c004_00110_qt c008_00134_s c009_00032_s c009_00102_s
c009_00190_dl c010_00013_s c012_00277_s c012_00302_s c013_00277_s c014_00206_s c014_00220_s
```

**Alte Zuordnung: ganze Rede beim Erzähler, Figur besetzt: 31**

```text
c007_00137_dl c007_00139_dl c007_00174_dl c007_00179_dl c007_00180_dl c007_00181_dl c007_00224_dl
c007_00228_dl c007_00234_dl c007_00242_dl c007_00244_dl c007_00246_dl c007_00248_dl c007_00249_dl
c007_00251_dl c007_00253_dl c007_00255_dl c007_00257_dl c007_00259_dl c007_00260_dl c007_00264_dl
c007_00269_dl c007_00271_dl c007_00272_dl c008_00074_s c009_00060_s c010_00093_dl c012_00055_dl c012_00059_dl
c013_00068_s c013_00410_dl
```

**Alte Zuordnung: Redeteil beim Erzähler: 11**

```text
c002_00138_s c010_00127_dl c015_00011_dl c015_00015_dl c015_00021_dl c015_00031_dl c015_00033_dl c015_00040_dl
c015_00047_dl c015_00048_dl c015_00065_dl
```

**Regel: Einschub zu kurz oder nicht erkannt: 98**

```text
c001_00054_dl c001_00083_dl c001_00085_dl c001_00092_dl c002_00042_dl c002_00048_dl c002_00050_s c002_00108_dl
c002_00110_dl c002_00157_dl c002_00159_dl c002_00165_dl c002_00191_dl c002_00195_dl c002_00197_dl
c003_00072_dl c003_00095_dl c003_00101_dl c003_00134_dl c003_00137_dl c003_00157_dl c003_00164_s c004_00035_dl
c004_00042_dl c004_00043_dl c004_00120_dl c004_00231_s c004_00352_dl c004_00369_dl c004_00371_dl c004_00375_s
c004_00381_dl c004_00384_dl c004_00400_dl c004_00407_dl c004_00419_dl c004_00430_dl c005_00034_dl
c005_00046_dl c005_00056_dl c005_00057_dl c005_00066_dl c005_00073_dl c005_00082_dl c006_00039_dl
c006_00062_dl c006_00111_dl c006_00144_dl c006_00156_dl c006_00172_dl c007_00232_dl c008_00009_dl
c008_00010_dl c008_00011_dl c008_00012_dl c008_00020_dl c008_00031_dl c008_00088_dl c008_00110_dl
c008_00111_dl c008_00112_dl c008_00119_dl c008_00121_dl c008_00172_dl c008_00175_dl c008_00193_dl
c008_00223_dl c009_00010_dl c009_00012_dl c009_00081_dl c009_00190_dl c009_00210_dl c009_00255_dl
c009_00259_dl c010_00080_dl c010_00087_dl c010_00094_dl c010_00098_dl c010_00106_dl c010_00108_dl
c011_00039_dl c011_00040_dl c011_00044_dl c011_00072_dl c011_00073_dl c012_00247_dl c012_00253_dl
c012_00276_dl c012_00306_dl c012_00316_dl c013_00314_dl c013_00324_dl c014_00117_s c014_00134_dl c015_00094_dl
c015_00106_dl c015_00274_dl c015_00366_dl
```

**Regel: Rede läuft in Erzähltext weiter (Verdacht): 41**

```text
c003_00067_s c003_00073_s c003_00075_s c003_00076_s c003_00077_s c003_00078_s c003_00079_s c003_00080_s
c003_00082_s c003_00086_s c003_00087_s c003_00088_s c003_00089_s c003_00090_s c003_00119_s c004_00040_s
c004_00051_s c004_00063_s c004_00064_s c004_00074_s c004_00078_s c004_00113_s c004_00118_s c004_00134_s
c004_00135_s c004_00136_s c006_00027_s c006_00028_s c006_00106_s c006_00107_s c006_00108_s c008_00135_s
c008_00209_s c008_00210_s c008_00212_s c008_00213_s c008_00214_s c008_00215_s c008_00216_s c008_00218_s
c008_00225_s
```

**Regel: Rede ohne Zeichen nicht erkannt: 64**

```text
c003_00033_dl c003_00034_dl c003_00035_dl c003_00036_dl c003_00037_dl c003_00038_dl c003_00039_dl
c003_00040_dl c003_00041_dl c003_00042_dl c003_00043_dl c003_00044_dl c003_00045_dl c003_00046_dl
c003_00047_dl c003_00048_dl c003_00049_dl c003_00050_dl c003_00051_dl c003_00052_dl c003_00053_dl
c003_00055_dl c003_00056_dl c003_00057_dl c003_00058_dl c003_00059_dl c003_00060_dl c005_00024_dl
c005_00025_dl c005_00103_dl c006_00085_dl c006_00086_dl c006_00149_dl c006_00150_dl c006_00151_dl
c006_00152_dl c006_00153_dl c006_00154_dl c007_00121_dl c007_00122_dl c007_00126_dl c007_00127_dl
c007_00128_dl c007_00129_dl c009_00055_dl c009_00075_dl c009_00079_dl c010_00008_dl c014_00251_dl
c014_00253_dl c014_00256_dl c014_00258_dl c014_00261_dl c014_00264_dl c014_00271_dl c014_00273_dl
c014_00275_dl c014_00277_dl c014_00283_dl c014_00285_dl c015_00217_dl c015_00424_dl c015_00425_dl
c015_00458_dl
```

**Figur in 420 nicht erkannt oder unbesetzt: 96**

```text
c002_00240_s c004_00289_dl c004_00296_dl c004_00301_dl c004_00303_dl c004_00311_dl c004_00340_dl c007_00138_dl
c007_00140_dl c007_00141_dl c007_00142_dl c007_00148_dl c007_00149_dl c007_00150_dl c007_00151_dl
c007_00172_dl c007_00173_dl c007_00175_dl c007_00270_dl c012_00021_dl c012_00022_s c012_00023_s c012_00025_dl
c012_00027_dl c012_00029_dl c012_00031_dl c012_00035_dl c012_00037_dl c012_00039_dl c012_00041_dl
c012_00043_dl c012_00045_dl c012_00047_dl c012_00049_dl c012_00051_dl c012_00053_dl c012_00057_dl
c012_00061_dl c012_00063_dl c012_00065_dl c012_00069_dl c012_00070_s c012_00071_s c012_00072_s c012_00074_dl
c012_00078_dl c012_00080_dl c012_00096_dl c012_00097_s c012_00100_dl c012_00104_dl c012_00109_dl c012_00118_dl
c012_00132_dl c012_00135_dl c012_00142_dl c012_00147_dl c012_00151_dl c012_00156_dl c012_00160_dl
c012_00164_dl c012_00168_dl c012_00174_dl c012_00176_dl c012_00179_dl c012_00181_dl c012_00183_dl
c012_00187_dl c012_00189_dl c012_00191_dl c012_00193_dl c012_00207_dl c012_00211_dl c012_00215_dl
c012_00219_dl c012_00225_dl c012_00229_dl c012_00233_dl c012_00238_dl c012_00243_dl c012_00245_dl
c012_00251_dl c012_00255_dl c012_00262_dl c012_00266_dl c012_00274_dl c012_00287_dl c012_00293_dl
c012_00297_dl c014_00103_s c014_00104_s c014_00105_s c015_00119_dl c015_00120_dl c015_00121_dl c015_00122_dl
```

**Ungeklärt: 4**

```text
c001_00326_s c002_00113_dl c005_00007_s c006_00036_s
```

**Statisten, die der Erzähler spricht**

- Germain (6): c009_00231_dl, c009_00235_dl, c009_00239_dl, c009_00243_dl, c009_00247_dl, c009_00251_dl

**Andere Figur als im Lauf vom 09.12.: 133**

- Louis XVIII → Le père Dantès (12): c002_00018_dl, c002_00025_s, c002_00032_dl, c002_00036_dl, c002_00042_dl, c002_00048_dl, c002_00053_dl, c002_00057_dl, c002_00062_dl, c002_00066_dl, c002_00074_dl, c002_00078_dl
- Noirtier de Villefort → Gérard de Villefort (8): c010_00016_s, c010_00017_s, c010_00054_dl, c010_00056_s, c010_00057_s, c010_00089_dl, c010_00091_dl, c010_00120_dl
- L'abbé Faria → Edmond Dantès (7): c013_00361_dl, c013_00363_dl, c013_00392_dl, c014_00144_dl, c014_00148_dl, c015_00078_dl, c015_00230_dl
- Edmond Dantès → Le père Dantès (6): c002_00082_dl, c002_00091_dl, c002_00095_dl, c002_00101_dl, c002_00135_dl, c004_00245_s
- Gérard de Villefort → Le gendarme (6): c007_00102_dl, c007_00104_dl, c007_00106_dl, c007_00109_dl, c007_00113_dl, c007_00115_dl
- Gaspard Caderousse → Le père Dantès (5): c002_00157_dl, c002_00161_dl, c002_00175_dl, c002_00179_dl, c004_00212_s
- Antoine → Le gendarme (5): c007_00026_dl, c007_00028_dl, c007_00036_dl, c007_00066_dl, c007_00068_dl
- Gaspard Caderousse → Danglars (4): c002_00252_dl, c002_00264_dl, c004_00451_s, c004_00455_s
- Duc de Blacas → Un convive des Saint-Méran (4): c005_00094_dl, c005_00095_dl, c005_00096_dl, c005_00097_dl
- Antoine → Le commissaire de police (4): c006_00013_dl, c006_00014_dl, c006_00016_dl, c006_00018_dl
- Capitaine Leclère → Edmond Dantès (4): c006_00123_dl, c006_00125_dl, c006_00126_dl, c006_00128_dl
- Gérard de Villefort → Le gouverneur du château d'If (4): c012_00138_dl, c012_00285_dl, c012_00308_dl, c012_00316_dl
- Baron Dandré → L'inspecteur général des prisons (4): c012_00306_dl, c012_00314_dl, c012_00318_dl, c012_00343_qt
- Gaspard Caderousse → Edmond Dantès (3): c002_00118_s, c015_00260_dl, c015_00266_dl
- Gaspard Caderousse → Un convive de la Réserve (3): c004_00284_dl, c004_00360_dl, c004_00362_dl
- M. Morrel → Le père Dantès (3): c004_00364_dl, c004_00369_dl, c004_00385_dl
- Edmond Dantès → Gérard de Villefort (3): c006_00145_dl, c010_00114_dl, c010_00116_dl
- L'abbé Faria → L'inspecteur général des prisons (3): c012_00124_dl, c012_00247_dl, c012_00289_dl
- Edmond Dantès → L'abbé Faria (3): c013_00360_dl, c013_00362_dl, c013_00364_s
- Napoléon Bonaparte → Edmond Dantès (2): c001_00148_s, c001_00149_s
- Danglars → Gaspard Caderousse (2): c002_00266_dl, c004_00441_s
- Antoine → Un convive de la Réserve (2): c004_00375_s, c004_00376_s
- Renée de Saint-Méran → Mademoiselle de Salvieux (2): c005_00073_dl, c005_00074_dl
- Edmond Dantès → Antoine (2): c007_00229_dl, c007_00230_dl
- Baron Dandré → Duc de Blacas (2): c008_00141_dl, c008_00169_s
- Louis XVIII → Duc de Blacas (2): c008_00163_s, c008_00185_dl
- Antoine → Germain (2): c009_00223_dl, c009_00227_dl
- Gérard de Villefort → Noirtier de Villefort (2): c010_00053_dl, c010_00055_dl
- Danglars → Edmond Dantès (2): c015_00264_dl, c015_00271_dl
- Edmond Dantès → M. Morrel (1): c001_00177_s
- M. Morrel → Edmond Dantès (1): c001_00297_dl
- Fernand Mondego → Danglars (1): c004_00083_dl
- Danglars → Fernand Mondego (1): c004_00084_dl
- Antoine → Le garçon de la Réserve (1): c004_00091_dl
- Gérard de Villefort → La marquise de Saint-Méran (1): c005_00038_dl
- Le marquis de Saint-Méran → La marquise de Saint-Méran (1): c005_00058_dl
- Louis XVIII → Le comte de Salvieux (1): c005_00115_dl
- La marquise de Saint-Méran → Un convive des Saint-Méran (1): c005_00132_dl
- L'abbé Faria → Antoine (1): c007_00205_dl
- Le marquis de Saint-Méran → Un convive des Saint-Méran (1): c008_00006_dl
- Le comte de Salvieux → Un convive des Saint-Méran (1): c008_00007_dl
- Baron Dandré → Un convive des Saint-Méran (1): c008_00008_dl
- Antoine → L'huissier du cabinet du roi (1): c008_00131_dl
- Louis XVIII → Baron Dandré (1): c008_00156_dl
- Louis XVIII → Gérard de Villefort (1): c010_00097_dl
- Mercédès → L'inspecteur général des prisons (1): c012_00114_dl
- Gérard de Villefort → L'inspecteur général des prisons (1): c012_00136_s
- Edmond Dantès → Le gouverneur du château d'If (1): c012_00281_dl
- Antoine → Le nouveau geôlier (1): c013_00277_s
- Gérard de Villefort → Edmond Dantès (1): c015_00289_dl
- Noirtier de Villefort → Edmond Dantès (1): c015_00291_dl

### Happy Prince DE

**Alte Zuordnung: Begleitsatz in Figurenstimme: 37**

```text
c002_00120_s c002_00123_s c002_00128_s c002_00130_s c002_00132_s c002_00135_s c002_00137_s c002_00139_s
c002_00141_s c002_00144_s c002_00146_s c002_00148_s c002_00150_s c002_00160_s c002_00168_s c002_00172_s
c002_00176_s c002_00179_s c002_00208_s c002_00360_s c002_00368_s c002_00372_s c002_00377_s c002_00380_s
c002_00382_s c002_00388_s c002_00396_s c002_00404_s c002_00406_s c002_00408_s c002_00413_s c002_00415_s
c002_00417_s c002_00420_s c002_00422_s c002_00424_s c002_00426_s
```

**Alte Zuordnung: Begleitsatz teilweise bei der Figur: 2**

```text
c001_00198_s c002_00213_s
```

**Ungeklärt: Rede ohne eigene Zeichen (Nebenfigur oder Regelfehler): 39**

```text
c001_00233_s c001_00234_s c002_00494_s c002_00501_s c002_00502_s c002_00508_s c002_00509_s c002_00510_s
c002_00514_s c002_00515_s c002_00544_s c002_00545_s c002_00546_s c002_00547_s c002_00548_s c002_00549_s
c002_00550_s c002_00551_s c002_00576_s c002_00591_s c002_00605_s c002_00607_s c002_00618_s c002_00682_s
c002_00701_s c002_00704_s c002_00732_s c002_00733_s c002_00744_s c002_00753_s c002_00765_s c002_00766_s
c002_00773_s c002_00774_s c002_00783_s c002_00794_s c002_00795_s c002_00809_s c002_00810_s
```

**Ungeklärt: 97**

```text
c001_00020_s c001_00021_s c001_00023_s c001_00168_s c001_00216_s c002_00027_s c002_00486_s c002_00495_s
c002_00499_s c002_00500_s c002_00503_s c002_00505_s c002_00507_s c002_00511_s c002_00513_s c002_00516_s
c002_00519_s c002_00527_s c002_00529_s c002_00532_s c002_00538_s c002_00539_s c002_00541_s c002_00543_s
c002_00552_s c002_00554_s c002_00556_s c002_00558_s c002_00560_s c002_00562_s c002_00566_s c002_00568_s
c002_00570_s c002_00572_s c002_00574_s c002_00575_s c002_00585_s c002_00587_s c002_00589_s c002_00590_s
c002_00599_s c002_00603_s c002_00604_s c002_00613_s c002_00614_s c002_00616_s c002_00617_s c002_00622_s
c002_00623_s c002_00625_s c002_00627_s c002_00629_s c002_00630_s c002_00631_s c002_00633_s c002_00636_s
c002_00639_s c002_00642_s c002_00652_s c002_00662_s c002_00672_s c002_00675_s c002_00681_s c002_00683_s
c002_00697_s c002_00699_s c002_00700_s c002_00707_s c002_00710_s c002_00711_s c002_00717_s c002_00719_s
c002_00722_s c002_00724_s c002_00727_s c002_00728_s c002_00731_s c002_00739_s c002_00740_s c002_00742_s
c002_00743_s c002_00748_s c002_00751_s c002_00752_s c002_00764_s c002_00772_s c002_00781_s c002_00782_s
c002_00793_s c002_00800_s c002_00801_s c002_00803_s c002_00808_s c002_00817_s c002_00825_s c002_00826_s
c002_00854_s
```
