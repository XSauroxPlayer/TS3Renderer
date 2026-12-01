# Motore di animazione (F2)

Il motore ricostruisce fuori dal gioco le matrici delle ossa che il gioco calcola, partendo dalle risorse dei
pacchetti del gioco (letti dalla cartella di installazione, mai copiati nel repo).

## Pezzi

- `engine/pkg.py`: indice dei pacchetti del gioco (base Delta, base Full, poi ogni EP/SP; vince il primo), RefPack,
  FNV. Cartella del gioco da `TS3_ROOT`, default `D:\Giochi\Electronic Arts`. Tutto il gioco in 0,8 s: 34.792 clip,
  2.847 rig.
- `engine/rig.py`: rig in chiaro (0x8EAF13DE). Il rig adulto D057FCC534C1BCBB letto dai pacchetti è identico a
  quello in memoria del gioco: stesse 257 ossa, stesso ordine e stessi genitori, stesse lunghezze delle ossa.
- `engine/clip.py`: clip (0x6B20C4F3), curve decodificate in float. Confrontato con s3py su 52.853 curve (solo
  come verifica, nessun codice copiato).
- `engine/pose.py`: clip campionata al tempo t; le ossa senza curva tengono la posa di riposo del rig. Le
  matrici sono nello spazio del modello, in vettori riga, come le scrive il registratore:
  `M[i] = L[i] @ M[genitore]`.

## Verifica contro il gioco: scena d'oro "clip pura" (2026-12-01)

La sonda espone `ts3r_clips <secondi> <clip> [+clip ...]`. Il Sim attivo esegue le clip una dopo l'altra con
`Sim.PlaySoloAnimation`: senza `+` passa da "solo_generic_noblend", con `+` da "solo_generic". Il registratore
gira intanto e i segni `clip begin/end` delimitano ogni clip.

Registrazione `20261201-143604_clips.ts3rec`, Pablo, velocità 2. Confronto con
`python tools/compare.py <rec> Pablo <clip>`: ogni posa registrata viene abbinata al tempo di clip che meglio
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

### Ancora fuori (livelli sopra la clip, prossimi passi)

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
