# Motore di animazione (F2)

Il motore ricostruisce fuori dal gioco le matrici delle ossa che il gioco calcola, partendo dalle risorse dei
pacchetti del gioco (letti dalla cartella di installazione, mai copiati nel repo).

## Pezzi

- `engine/pkg.py`: indice dei pacchetti del gioco (base Delta, base Full, poi ogni EP/SP; vince il primo), RefPack,
  FNV. Cartella del gioco da `TS3_ROOT`, default `D:\Giochi\Electronic Arts`. Tutto il gioco in 0,8 s: 34.792 clip,
  2.847 rig.
- `engine/rig.py`: rig in chiaro (0x8EAF13DE). Il rig adulto D057FCC534C1BCBB letto dai pacchetti è identico a
  quello in memoria del gioco: stesse 257 ossa, stesso ordine e stessi genitori, stesse lunghezze delle ossa.
- `engine/clip.py`: clip (0x6B20C4F3), chiavi decodificate in float32 come le decodifica il gioco (formati
  0x09-0x14; i formati 1-8 non sono letti e finiscono in `Clip.skipped`).
- `engine/pose.py`: clip campionata al tempo t (`sample`), nodo additivo, matrici delle ossa (`matrices`), tutto
  in float32 nell'ordine di operazioni del gioco. Le matrici sono nello spazio del modello, in vettori riga, come
  le scrive il registratore: `M[i] = L[i] @ M[genitore]`.
- `engine/mixer.py`, `engine/blend.py`, `engine/ik.py`, `engine/lookat.py`, `engine/heading.py`: gli altri nodi dell'albero di pose
  (`docs/albero-pose.md`).
- `engine/sequence.py`: le tracce dell'oggetto (`docs/albero-pose.md`). `engine/jazz.py`: le macchine a stati Jazz e
  la richiesta di un nodo `Play`. `engine/driver.py`: il driver Jazz, cioè in che tick esce ogni play
  (`docs/jazz.md`).

## Albero intero identico al bit (2026-12-01, formato 4)

`python tools/compare.py <rec>` esegue col motore ogni albero di pose registrato, dalle foglie alla radice: ogni
nodo riceve l'uscita del motore per i suoi figli, non quella registrata. Dal gioco prende solo gli ingressi: chiave
e tempo delle clip, pesi dei nodi, buffer additivo, tabella dei bersagli IK, stato e bersagli dello sguardo, e la
posa dei nodi che non si calcolano dai figli (fotogramma in cache B3F291F8, nodo di azzeramento 33E02B1D).

Sulla registrazione `20261201-154748_clips.ts3rec` (Pablo, 12 clip): 1.709 alberi, 1.454 aggiornamenti, differenza
**0** su ogni osso della posa alla radice e su tutte le matrici consegnate al disegno; 0 anche su ogni nodo
intermedio (2.710 clip, 2.092 miscelatori, 193 miscele di due clip, 2.092 additivi, IK e sguardo, 1.311 miscele di
fotogrammi). Le sezioni qui sotto raccontano come ci si è arrivati; i loro numeri sono superati.

## Verifica contro il gioco: scena d'oro "clip pura" (2026-12-01)

La sonda espone `ts3r_clips <secondi> <clip> [+clip ...]`. Il Sim attivo esegue le clip una dopo l'altra con
`Sim.PlaySoloAnimation`: senza `+` passa da "solo_generic_noblend", con `+` da "solo_generic". Il registratore
gira intanto e i segni `clip begin/end` delimitano ogni clip.

Registrazione `20261201-143604_clips.ts3rec`, Pablo, velocità 2. Confronto con lo
strumento di allora (`tools/compare.py <rec> Pablo <clip>`, poi sostituito): ogni posa registrata veniva abbinata al tempo di clip che meglio
spiega le ossa del corpo.

| clip | corpo: posizione media / p95 | corpo: rotazione media / p95 | dita: rotazione media |
|---|---|---|---|
| a_react_cheer3_standing_x | 0,15 / 0,60 cm | 0,37 / 1,42° | 3,85° |
| a_idle_neutral_stretchArms_x | 0,13 / 0,72 cm | 0,31 / 1,78° | 0,82° |
| a_dance_dif_posCHandFlowFootHop_x | 0,23 / 0,92 cm | 0,58 / 2,75° | 1,97° |

### Risultati

- **Interpolazione:** lineare tra le chiavi (lerp delle posizioni; per i quaternioni nlerp sull'arco corto). Il
  gioco non tiene l'ultima chiave come facevano gli strumenti offline precedenti. Sulla danza la versione a gradini
  è peggiore (rotazione del corpo 0,91° contro 0,58°, dita 3,0° contro 2,0°).
- **Convenzione dei quaternioni:** (x, y, z, w) del clip con `pose.quat_rows` (vettori riga) dà direttamente le
  rotazioni locali del gioco. Nessun "+90°" serve per le ossa del Sim.
- **Tempo:** l'orologio dell'animazione segue il tempo di gioco (3,00x a velocità 2). Quando il gioco si blocca
  l'animazione si ferma, poi salta in avanti per recuperare. `interp = -1` nella posa marca i fotogrammi in cui la
  simulazione non è avanzata. Per questo la fedeltà della posa si misura separata dal tempo.

## Nodo clip con il tempo del gioco (2026-12-01, formato 3)

Registrazione `20261201-152529_clips.ts3rec` (Pablo, velocità 1, albero di pose tracciato). Il tempo di clip non è
più stimato: si legge dal nodo clip (+0x3C0), che il gioco valuta sempre a fotogrammi interi di simulazione; la
posa disegnata è la miscela di due fotogrammi secondo `interp` (`docs/albero-pose.md`).

`python tools/clipnodes.py <rec>` confronta l'uscita di ogni nodo clip (LOCAL) con la clip campionata dal motore
allo stesso tempo, sulle ossa con una curva:

| clip | valutazioni | posizione: peggiore | quaternione: peggiore / mediana |
|---|---|---|---|
| a_react_cheer3_standing_x | 264 | 2,9e-7 | 5,9e-7 / 3,9e-8 |
| a_idle_neutral_stretchArms_x | 259 | 3,2e-6 | 5,4e-7 / 3,8e-8 |
| a_dance_dif_posCHandFlowFootHop_x | 514 | 1,8e-6 | 1,4e-6 / 3,9e-8 |
| a_idle_neutral_loop_2 | 96 | 5,7e-8 | 1,2e-7 / 3,9e-8 |
| a_expressions_smile4_x | 76 | 6,8e-3 | 0,30 / 1,5e-4 |

Due regole trovate, che correggono i risultati della sezione precedente (il modo `linear` resta solo per
confronto):

- **Fotogrammi senza chiave:** ripetono la chiave precedente; si interpola solo nell'ultimo fotogramma prima di una
  chiave. Con l'interpolazione su tutto l'intervallo le dita sbagliavano fino a 0,13 sul quaternione: era questo
  l'errore di 1–4° delle dita, non un livello di posa delle mani.
- **Normalizzazione:** ogni quaternione campionato viene normalizzato, anche sulle chiavi (senza: 1e-4, mezzo passo
  dei 12 bit).

Anche la cima dell'albero è riprodotta (`python tools/frameblend.py <rec>`, 726 aggiornamenti): la miscela dei due
fotogrammi di simulazione a 1,5e-7 e le matrici di tutte le ossa a 6,6e-7 partendo dalla posa locale del gioco.
Per le matrici serviva la scala delle ossa del viso (`pose.model_matrices(..., scale)`): senza, il naso sbagliava
di 0,3. In mezzo, il buffer additivo e i due nodi IK sono riprodotti (gli IK identici al bit: `engine/ik.py`,
`python tools/ik.py <rec>`); resta lo sguardo: tabella in `docs/albero-pose.md`.

Dita, slot, `footInfo`, `Info*` e pali IK escono dal nodo clip già uguali al gioco. Restano da riprodurre, in
ordine: le clip di espressione, i nodi sopra la clip (miscelatore, D3DFC020, 06B264EA, 87EB0331, F40282A6), la
miscela dei due fotogrammi e la costruzione delle matrici, fino all'uguaglianza a float32.

### Ancora fuori (misure della prima scena d'oro, tempo stimato)

- **Testa e viso** (sottoalbero di `b__Neck__`): 25–45° di differenza. Collo e testa vengono mossi da un livello
  del gioco, probabilmente lo sguardo che segue un bersaglio (look-at); i muscoli del viso dalle espressioni o dal
  battito delle palpebre. Da isolare con una registrazione in cui il Sim non ha nulla da guardare, oppure leggendo
  il codice look-at nel decompilato.
- **Dita:** 1–4°. Possibile livello di posa delle mani; da verificare.
- **Slot e ossa di aiuto** (`*_slot`, `*Target*`, ossa senza `b__`): nel rig hanno posa di riposo zero, in gioco
  hanno valori costanti per ogni Sim ma diversi tra un Sim e l'altro. Dipendono quindi dalla forma del corpo
  (delta delle ossa di CAS, BOND). `slotOffset`, `Info*` e `footInfo` cambiano nel tempo: li muove il gioco
  (IK e piedi).
- **Estremità della clip:** le pose vicino a inizio e fine mescolano la clip precedente e la successiva, anche
  in "noblend". Questo è il lavoro del mixer.
