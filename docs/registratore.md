# Registratore (TS3Rec.asi)

Plugin ASI per TS3W.exe 1.67 (timbro PE `0x52D872DA`). Registra, per ogni oggetto animato che il gioco disegna e per
ogni fotogramma di disegno, le matrici finali di tutte le ossa: la posa vista a schermo, dopo clip, mixer, IK e
interpolazione fra fotogrammi di simulazione.

## Uso
1. `powershell -ExecutionPolicy Bypass -File tools\build-recorder.ps1`: compila e prova fuori dal gioco
   (`SELFTEST PASS`).
2. `tools\install-recorder.ps1` copia `out\TS3Rec.asi` in `Game\Bin` (`-Remove` lo toglie). Rifiuta se il gioco gira.
3. A gioco aperto, scrivere `<secondi> [etichetta]` in
   `Documents\Electronic Arts\The Sims 3\TS3Rec\record.txt`. Il registratore lo cancella e registra in
   `TS3Rec\<data-ora>_<etichetta>.ts3rec`; `stop.txt` nella stessa cartella ferma prima. Registro: `TS3Rec\TS3Rec.log`
   (ogni 30 s il numero di chiamate dei due agganci).
4. `python tools\ts3rec.py <file>` riassume la registrazione per oggetto.

## Dove si aggancia (letto in Ghidra, `all.c` di `TheSims3AspirationSystem/out/tmp/native_ik`)
- **`FUN_00940b10` (RVA 0x540B10), aggiornamento della posa di un oggetto lato disegno.**
  `int __cdecl(uint simFrame, int* cur, int* prev, float interp, ISceneObject* obj)`. È chiamata da
  `FUN_006938d0`, dentro il ciclo dei messaggi FrameDB (`FUN_00693b90`, opzioni "Show FrameDB updates" e
  "Frame Interpolation"). Alloca una `Animation/RigPose`, valuta l'albero di pose (`PoseEvalNode`) per i fotogrammi
  `simFrame` e `simFrame+1` e li fonde con pesi `1-interp` e `interp`, poi chiama `FUN_00573430`.
  - `obj->vt[3](0x17F1D88)` restituisce un componente senza contare riferimenti (il gioco non lo rilascia). Nel
    componente, `+0x80..+0xBC` è la matrice 4x4 del mondo dell'oggetto (la stessa `obj+0x80` della spec dell'IK).
- **`FUN_00573430` (RVA 0x173430), `RenderState::BuildWorldMatrices(RigPose*)`, `__thiscall`.**
  `renderState+0x20` è il `RigResource`, `renderState+0x28` è il buffer "Animation/RenderState/WorldMatrices",
  0x40 byte per osso. Lo riempie `FUN_00574560(rigPose, out)`: per ogni osso, se il genitore (`FUN_005757b0`, campo
  `+0x58` della voce dell'osso) è -1 copia la trasformazione locale, altrimenti `out[i] = out[genitore] * locale`.
  Quindi le matrici sono **nello spazio del modello**; il mondo è `world * model`.
  Altri chiamanti: `FUN_0093fc60` (dentro lo stesso aggiornamento) e `FUN_00d59d50` (percorso diverso, registrato
  con `obj = 0`).
- **Rig:** le voci delle ossa stanno nel vettore `rig+0x28` (inizio `+0x2C`, fine `+0x30`), 0x70 byte ciascuna;
  `rigPose+0x52` è il numero di ossa. `Rig::BoneIndexByHash` (0x175C80) cerca in una mappa a `rig+0x14` e legge
  l'indice al nodo `+0x50`. Dove stia l'hash del nome dentro la voce da 0x70 non è ancora noto: il registratore
  salva le voci intere (blocco `RIG `) e lo si trova offline confrontando con gli hash FNV-1 32 dei nomi del `_RIG`.
- **Identità:** `BindIkTargets` (`FUN_005695a0`) legge l'id a 64 bit di un oggetto a `+0x08/+0x0C`. Il registratore
  salva quei due campi sia dell'oggetto sia del componente, e i primi byte di entrambi (blocco `OBJ `), per
  confrontarli con gli `ObjectGuid` del lato script.

## Formato `.ts3rec`
Definito in `native/recorder/Recorder.h`, letto da `tools/ts3rec.py`: intestazione, poi blocchi
`{tag, dimensione, dati}`.
- `POSE`: tempo (QPC), thread, `simFrame` e `interp` dell'aggiornamento che la contiene, oggetto, id, componente,
  matrice del mondo, render state, rig, numero di ossa, poi le matrici 4x4 di tutte le ossa.
- `RIG `: una volta per rig, i primi 0x40 byte e tutte le voci delle ossa.
- `OBJ `: una volta per oggetto, 0x100 byte dell'oggetto e 0x300 del componente.
- `MARK`: inizio e fine della registrazione.

## Ancora da verificare in gioco (F0)
- che gli agganci scattino (righe "calls in the last 30 s" nel registro);
- dove sta l'hash del nome nelle voci delle ossa, e che i nomi di un Sim tornino;
- che le matrici siano plausibili (altezza della testa di un adulto, ossa delle mani alla fine delle braccia);
- se `+0x08/+0x0C` dell'oggetto o del componente è l'`ObjectGuid` dello script;
- la convenzione delle matrici (righe o colonne) e quindi come comporre `world * model`.
