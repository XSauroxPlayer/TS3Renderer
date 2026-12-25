# TS3Renderer

[English](README.md)

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/xsauroxplayer)

Una replica fuori dal gioco del motore di animazione di The Sims 3, per correggere nelle mod le animazioni tra Sim,
animali e oggetti senza avviare il gioco. Registra quello che calcola il gioco vero (TS3W.exe 1.67), ripete la stessa
pipeline in Python e confronta le due, osso per osso, al bit.

## Stato

Su tutte le registrazioni fatte finora (sedersi, computer, trasporto, frigo, abbracci, un bambino, un cane, un gatto)
il motore dà le matrici delle ossa del gioco **identiche al bit**: campionamento dei clip, miscele, mixer, forma del
corpo additiva, IK verso gli slot degli oggetti, sguardo, direzione, pose in cache e i nodi propri degli animali
(respiro, root bind, il loro sguardo e la loro direzione). Dal gioco vengono ancora solo dati in ingresso, non
calcoli: il percorso, le scelte degli script (cosa guarda un Sim) e i tempi del disegno.
`docs/albero-pose.md` elenca ogni nodo e regola, con la funzione del gioco da cui viene.

La catena dalle chiamate degli script di una scena alle ossa c'è, pezzo per pezzo, ciascuno verificato contro il
gioco: driver Jazz → tracce (`engine/driver.py`, `engine/sequence.py`), tracce → albero di pose della simulazione
(`engine/simtree.py`, `tools/simtree.py`), albero di pose → posa disegnata (`engine/poser.py`,
`tools/posercheck.py`, che esegue ogni aggiornamento registrato partendo dai soli alberi della simulazione).

`tools/scene.py` riproduce una scena lungo quella catena senza il gioco: gli oggetti, le macchine a stati Jazz
che gli script guiderebbero e le chiamate degli script tick per tick (`examples/hug.json`, due Sim che si
abbracciano). Scrive le matrici delle ossa di ogni oggetto per tick. Quello che il gioco deciderebbe altrove ha un
valore predefinito: il caso da un seme, niente percorso, nessuno sguardo se non richiesto. L'outfit di un Sim
nella scena dà la sua forma del corpo e le sue mesh: `tools/meshview.py` le disegna deformate dalle matrici della
scena (ombreggiatura piatta, senza texture né morph di grasso e muscoli). Un Sim con `"life": true` riceve ciò che
il gioco dà a ogni Sim che crea: il primo idle, poi i driver dell'idle e del viso con la sua età e il suo sesso;
verificato su tutti i 13 Sim nati nelle registrazioni, le cui richieste alle tracce escono uguali a quelle del gioco
(`tools/scenecheck.py --plays --steps`, con il caso dell'idle preso da `tools/jazzwalk.py`). Le `"choices"` di un
driver rigiocano una corsa così; una chiamata `"play"` fa partire un clip direttamente su una traccia. I file di
scena possono usare i nomi di stati, parametri e valori (`"param": "x:Age", "value": "Adult"`); `tools/jazznames.py` trova i nomi
della maggior parte degli hash Jazz negli assembly degli script del gioco installato e li scrive in `out/` per
l'output degli strumenti.

`tools/scenecheck.py` confronta una scena con una registrazione dello stesso momento, disegnandola quando il gioco
ha disegnato. In `examples/hug.json` (due idle, il sociale, il ponte fra loro) gli 86 tick dell'abbraccio escono con
ogni matrice delle ossa dei due Sim uguale bit per bit, da quattro tick dopo l'inizio delle clip (prima la testa di
Pablo esce da uno sguardo che la scena non ha). `tools/rec2scene.py` scrive una scena da un tratto di una
registrazione: gli oggetti dove il gioco li aveva, i driver acquisiti nel tratto con il loro caso, le chiamate degli
script e, con le opzioni, quello che gli script hanno fatto fuori da Jazz (bersagli dello sguardo, stacchi, altre
richieste alle tracce) e quello che tracce e stati della posa tenevano all'inizio del tratto. Il frigorifero (Pablo
lo apre, prende la vaschetta del gelato, lo chiude: due macchine, tre oggetti) esce uguale bit per bit dal terzo
tick fino a quando il gioco porta via Pablo col percorso, 127 tick, con ogni richiesta alle tracce dei tre oggetti
uguale.

Anche le mod: una scena può caricare pacchetti in più (`"packages"`), creare un oggetto dal suo OBJD (`"objd"`,
disegnato con la sua mesh) e metterlo rispetto a un altro (`"at"`). Un premio di TS2 convertito da
TheSims3AspirationSystem (il GeniaLatte, una clip del Sim e quella accoppiata dell'oggetto, registrate con il comando
`ts3r_objclip` della sonda) esce uguale bit per bit da quando parte la clip convertita. `tools/animcheck.py` cerca i
difetti di una scena: il corpo dentro un oggetto o dentro sé stesso, piedi sotto il pavimento o che scivolano, salti
improvvisi. Sul GeniaLatte trova il salto che si vede anche nel gioco: l'IK dell'idle (mani sulle cosce, piedi e
radice fermi nel mondo) molla tutto in un colpo quando finisce la fusione di 0,53 s verso una clip convertita senza
catene IK. `tools/ikfix.py` rigioca la scena dando alla clip i
canali IK che hanno le clip del gioco (calcolati dalla sua posa: ossa world, offset delle mani, poli): nessuno scatto,
e dopo la fusione la posa resta quella della clip (0,09 cm in media). `tools/clipcheck.py` legge tutte le clip del
Sim dei pacchetti di una mod, senza scena: catene IK mancanti, poli non animati, ossa che in un fotogramma ruotano più
di quanto facciano le clip del gioco (un polso che si capovolge), mani che escono dalla traiettoria fra due
fotogrammi quando un braccio cambia bersaglio. `tools/clipfix.py` scrive la correzione: una
copia del pacchetto le cui clip adulte del Sim hanno quei canali IK e i capovolgimenti di un fotogramma smussati,
come pure mani, piedi o testa che escono dalla traiettoria per uno-tre fotogrammi e tornano, e un fotogramma del
tronco che esce da una piroetta; ogni clip riletta e verificata, ogni altra risorsa copiata com'è. Le soglie lasciano
intatte tutte le clip adulte del Sim del gioco (FullBuild0). Verificato in gioco: `getSmartMilk_success` del
GeniaLatte suonata dal pacchetto scritto non scatta più alla fine della fusione (prima radice 5,5 cm e mano sinistra
55 cm in un fotogramma; dopo meno di 1 e 2 cm, come si muove la clip). Sulle 145 clip delle ricompense di
TheSims3AspirationSystem registrate nei due modi, le clip con uno scatto oltre 10 cm nella fusione sono passate da 93
a 4, quelle con uno scatto oltre 30 cm dopo da 9 a 1.

Il registratore può anche far girare il gioco in background (`tools/bgrun.py`), per registrare mentre qualcuno usa
il PC: la finestra resta dietro le altre e non si attiva mai, mouse e tastiera veri non arrivano al gioco, e il test
lo guida con clic, tasti e righe di console e prende gli screenshot dal back buffer.

## Requisiti

- Windows, Python 3.12+ con `numpy` (`pip install -r requirements.txt`). `engine/f32.py` esegue le istruzioni x86
  `rsqrtss` / `rcpss` stesse, quindi il motore richiede una CPU x86-64.
- The Sims 3 installato. Le risorse si leggono dai pacchetti installati, mai copiate: la cartella si trova dal
  registro, oppure `TS3_ROOT` indica quella che contiene `The Sims 3` e le espansioni. `TS3_USER` cambia la cartella
  Documenti (per le mod).
- Per registrare: Visual Studio 2022 (C++ x86) per il registratore, .NET SDK e s3pe per la sonda di script (vedi
  [CONTRIBUTING.md](CONTRIBUTING.md)). Le partite in background (`tools/bgrun.py`) vogliono anche l'aiutante elevato
  di TS3PlayTestingTools, uno strumento a parte non pubblicato qui; le correzioni delle mod non hanno bisogno di nulla di questo.

## Per iniziare

```
pip install -r requirements.txt
python -m pytest -q tests                      # senza gioco
python tools/compare.py <registrazione.ts3rec> # motore contro gioco su una registrazione, nodo per nodo
python tools/posercheck.py <registrazione.ts3rec>   # le pose disegnate dai soli alberi della simulazione
python tools/scene.py examples/hug.json             # una scena giocata dal solo motore: matrici delle ossa per tick
python tools/meshview.py examples/hug.npz           # i suoi Sim disegnati con le mesh dei loro outfit
python tools/scenecheck.py examples/hug.json <registrazione abbraccio> 3629 84   # la scena contro il gioco
python tools/rec2scene.py <reg> <primo> <ultimo> <id oggetti> --choices --looks --others --before --out s.json
python tools/bodyshape.py <registrazione.ts3rec>
python tools/animcheck.py s.npz --start <tick>  # difetti di una scena giocata: dentro gli oggetti, pavimento, scatti
python tools/ikfix.py s.json <clip> corretta.npz  # la stessa scena con la clip dotata dei canali IK del gioco
python tools/ikpull.py <registrazione.ts3rec> --names mod.package  # quanto l'IK del gioco ha spostato mani, piedi, bacino di ogni clip
python tools/rec2npz.py <registrazione.ts3rec> s.npz --objd <OBJD>  # le pose di una registrazione come npz di scena, per animcheck
python tools/seatcheck.py --package mod.package     # ogni seduta di una mod, senza gioco: il Sim galleggia, affonda, siede a metà?
python tools/seatcheck.py --clips --package mod.package  # le clip da seduto della mod sulle sedie e sul divano del gioco
python tools/seatcheck.py s.npz                     # lo stesso per un Sim registrato su una seduta della mod
python tools/clipcheck.py <pacchetto o cartella della mod>   # controllo rapido delle clip del Sim, senza scena
python tools/clipdiff.py <vecchia> <nuova>                   # due versioni delle clip del Sim di una mod: cosa migliora e cosa peggiora
python tools/paircheck.py <pacchetto o cartella della mod>   # ogni clip del Sim contro la clip del suo oggetto
python tools/jazzcheck.py <pacchetto o cartella della mod> [--out corretti]   # macchine Jazz non come quelle di EA, riparate
python tools/clipfix.py mod.package corretto.package       # le clip adulte del Sim della mod con le correzioni scritte
python tools/modfix.py <cartella della mod> --out corretti  # clipfix su ogni pacchetto, e un report per l'autore
python tools/bgrun.py start                         # il gioco in background, per registrare con il PC in uso
```

Le registrazioni sono file `.ts3rec` scritti dal registratore in `out\recs` di questo repository (la cartella indicata in
`Documenti\Electronic Arts\The Sims 3\TS3Rec\output.txt`, scritto da `tools\install-recorder.ps1`; senza, in `TS3Rec`).
Contengono dati calcolati dal gioco, quindi non sono condivise qui: fatene di vostre (`docs/registratore.md`).

## Correggere le animazioni del Sim di una mod

Per chi fa mod, senza registrazioni e senza avviare il gioco (il gioco deve essere installato: dai suoi pacchetti
viene lo scheletro del Sim):

```
python tools/modfix.py "<cartella della mod in Mods, o alcuni suoi pacchetti>" --out corretti
```

In `corretti/` va una copia di ogni pacchetto le cui clip adulte del Sim avevano bisogno di qualcosa, con gli stessi
nomi: mettetele al posto degli originali (tenendo gli originali fuori da `Mods`). L'attore di una clip si legge dal
nome, oltre un eventuale prefisso della mod (`cpTS4_a2o_cowplant_feed_idle_x` è di un adulto), e dalla sua fine
(`a2p_..._y` è del bambino piccolo); le clip di bambini, bambini piccoli e animali (`ad`, `al`, `ac`, `ah`...) restano
fuori. Cosa ricevono le copie:

- le catene IK che hanno le clip del gioco (piedi e radice nel mondo, mani, poli), calcolate dalla posa di ogni
  clip, così la clip entra dagli idle dei Sim senza lo scatto alla fine della fusione;
- i capovolgimenti di un osso per un fotogramma smussati (un polso girato per una key), le mani, i piedi o la testa
  che escono dalla traiettoria per uno-tre fotogrammi e tornano, e un fotogramma del corpo che esce da una piroetta;
- una torsione che la sorgente teneva fra -90 e 90 gradi fatta proseguire oltre 90 (un polso la cui pelle girava di
  170 gradi in un fotogramma);
- nella clip di un oggetto accoppiata a una clip del Sim (`o2a_x` con `a2o_x`), un osso con una key fuori dalla sua
  rotazione per un fotogramma (la controrotazione di una manovella con una key a metà del salto di 360 gradi: lo slot
  che il Sim tiene con l'IK girava di 148 gradi e la mano saltava di 30 cm), e le braccia della clip del Sim che
  tengono quell'oggetto negli stessi fotogrammi (il convertitore le aveva prese dalla key sbagliata). Fra le 3503
  clip di oggetti del gioco una sola ha una key così;
- una clip che ha già i bersagli nel mondo ma nessun bersaglio attivo su un braccio riceve anche quello del braccio
  (le 24 clip con la borsa della spesa di Open for Business: l'unico bersaglio della mano sinistra non pesa mai, così
  il gioco teneva quella mano dove l'aveva messa la clip precedente per tutta la fusione e alla fine saltava di 33 cm).
  Lo stesso vale per bersagli con peso 0 per tutta la clip: conversioni da TS4 come CowplantTS4 e clip del telefono
  modificate saltavano in gioco di 17,6 cm (mediana), corrette di 1,65 cm (50 clip). Un Sim seduto o sdraiato su un
  oggetto (piedi e radice tenuti sul suo `sit_template`) resta com'è;
- un ciclo il cui primo fotogramma o i primi due tengono un'altra posa prende la posa su cui si chiude l'ultimo
  fotogramma (una mano a 66 cm all'inizio di ogni giro di `repossess_loopUpDown`; una clip delle ricompense, una di
  Open for Business, nessuna di 1500 del gioco).

Le clip convertite ricevono anche due correzioni di cui le clip del gioco hanno raramente bisogno (`--keep-turns`
le lascia fuori):
- la rotazione di un osso oltre 90 gradi in un fotogramma che poi resta (una posa della mano cambiata di colpo) è
  distribuita su alcuni fotogrammi, al massimo 30 gradi ciascuno, salvo che l'osso si muova veloce (un lancio): in
  gioco la mano di `LemonadeStandAdult_SellAdult` è passata da 86 a 16 gradi per 1/60 s di cambio di rotazione, dove
  le clip del gioco restano sotto 30 (cambierebbe 50 delle 3343 clip del gioco: prese con le dita, qualche polso);
  una distribuzione che fa girare più veloce di prima, nel modello, un osso dell'arto sotto di essa viene annullata
  (una coscia e un piede che girano l'uno contro l'altro attorno a un polpaccio troppo veloce da distribuire: il
  piede, prima fermo, girava di 127 gradi in un fotogramma);
- un arto che trema (un passo oltre 45 gradi fra passi nel verso opposto, dove il percorso fra i fotogrammi attorno è
  lento: il braccio di reNuYuSenso_getOut che ruota di +21, -63, +32 gradi fra passi di 4-9) viene smussato, salvo
  che la mano o il piede alla sua estremità mantenga un percorso regolare (un avambraccio che si torce mentre la mano
  ruota nel verso opposto: smussato da solo, la mano salterebbe); la rotazione della mano di reNuYuSenso_getOut per
  fotogramma è passata da 70 a 8 gradi. Le clip del gioco lo fanno in 32 su 3343 (fuoco, risse), le ricompense in 13
  su 348, Open for Business in 47 su 901.

Le braccia sono lasciate all'IK dove il bersaglio di un oggetto le tiene del tutto. Sulle ricompense in gioco le
rotazioni delle ossa oltre 60 gradi per 1/60 s dopo la fusione sono passate da 11 clip a 1, e nessuna è peggiorata
nelle prove ripetute.

Ogni regola è tarata sulle clip adulte del Sim del gioco (le 3343 di FullBuild0): le regole della traiettoria e
della piroetta non ne cambierebbero nessuna; quella dei capovolgimenti ne smussa 45 (19 solo sulle dita, le altre per
lo più nelle risse), e 13 hanno lo stesso scivolone della torsione (i polsi negli abbracci a letto). `corretti/report.md`
elenca, per pacchetto e clip, cosa è stato cambiato e cosa resta all'autore (un corpo che parte a metri dalla radice
della clip, una posa della mano cambiata in un fotogramma, un braccio che cambia bersaglio di colpo...) e cosa farne.
Il report contiene anche ciò che danno i controlli più sotto sulle macchine Jazz, sulle sedute e sulle clip da seduto
del pacchetto (jazzcheck, seatcheck --package e --clips: una seduta su cui il Sim galleggia o in cui affonda, una clip
da seduto con le gambe dritte, un oggetto di scena che nessun pacchetto ha), così un solo comando copre una mod;
`--no-seats` salta le sedute.
`tools/clipcheck.py` dà le stesse segnalazioni senza scrivere nulla. Verificato in gioco sulle ricompense di
TheSims3AspirationSystem (145 clip registrate nei due modi): le clip con uno scatto oltre 10 cm entrando sono passate
da 93 a 4. Sulla conversione Open for Business di Elanvr (59 clip, ognuna registrata almeno due volte nei due modi) lo
scatto mediano è passato da 20,8 a 1,7 cm (le clip del gioco: 2,0) e le clip oltre 10 cm da 39 a 1 (un ciclo di
scossa elettrica, in cui il gioco entra dalla sua clip d'inizio, non da un idle come nel test).

`tools/paircheck.py` controlla ogni clip del Sim contro la clip del suo oggetto (`a2o_x` contro `o2a_x`). Dove l'IK
del Sim tiene una mano sull'oggetto a peso pieno, il gioco mette la mano sullo slot dell'oggetto più l'offset della
clip, che un convertitore ricava dalla mano della clip stessa: le due coincidono (0,1 cm in tutte le coppie delle
ricompense). Segnala i fotogrammi in cui si separano (un braccio cambiato senza il suo oggetto) e uno slot che salta
per un fotogramma (la manovella della macchina dei soldi falsi: 17 cm al fotogramma 41 di `counterfeit_stop`). Il
punto del Sim nello spazio dell'oggetto, se non è dato, viene stimato e risulta quello della mod al millimetro.
modfix mette queste segnalazioni nel suo report. Misurato in gioco (17/12/2026), le interazioni della mod fanno
partire le due clip di una coppia entro 0,03 s, come paircheck presuppone.

`tools/jazzcheck.py` legge le macchine Jazz di una mod come sono fatte quelle del gioco (si leggono tutte quelle del
gioco e le 349 dei 74 pacchetti di mod installati qui; due no). Ripara il pattern di un nodo Play scritto senza lo zero
che EA mette dopo i caratteri (lo scrittore di s3py lo omette): altrimenti un pattern di lunghezza pari come `{Clip}`
finisce 4 byte prima. Con la vasca dell'amore di TheSims3AspirationSystem il gioco andava in crash nel codice Jazz a
ogni ingresso (ACCESS_VIOLATION a 0x007f74e3, due volte su due); con le macchine riparate il Sim entra e si siede
(17/12/2026). Anche modfix le ripara e le elenca nel report.
Elenca anche i prop che le macchine di una mod creano da un oggetto che nessun pacchetto installato ha (quelli della
mod, le altre mod, i prodotti del gioco): il gioco non crea niente e la mano del Sim resta vuota. Dei 540 oggetti di
questo tipo nelle macchine del gioco e delle mod installate, qui ne mancavano cinque: oggetti dello store e di
espansioni non installati, e l'ecografo di una mod sulla gravidanza di terzi, lasciato fuori dal suo download.
`--no-props` salta questo controllo (legge l'indice di ogni pacchetto installato, circa 30 s).

`tools/seatcheck.py` dice come si siede un Sim su una sedia, un divano, uno sgabello o una panca di una mod: quanto la
parte bassa del busto e le cosce galleggiano sopra le facce rivolte in alto della seduta, quanto vi affondano, quanta
parte vi poggia, e se le braccia entrano nei braccioli. La seduta di una mod usa lo script e le clip del gioco, così una
mesh che non corrisponde alle sue ossa di seduta si vede qui. Con `--package` non serve avviare il gioco: siede un Sim
su ogni osso di seduta con ogni ciclo che il gioco vi esegue e risolve l'IK delle clip sulle ossa della seduta come fa
il gioco; su 122 sedute registrate in gioco dà gli stessi numeri (distanza entro 0,1 cm in 9 casi su 10). I limiti
stanno appena oltre le sedute del gioco (205, in ogni postura, nessuna segnalata); una seduta spostata di 8 cm viene
trovata, 3-5 cm restano in quello che fanno le sedute del gioco. Con `--clips` controlla invece le clip della mod per
un Sim seduto, sulle sedie e su un divano del gioco base: una clip che tiene il Sim sopra la seduta o dentro, e una che
lascia le gambe dritte (una clip del solo busto di un altro gioco, come le sovrapposizioni da seduto di TS2, fatta
diventare una clip di tutto il corpo: il Sim sta in piedi nella sedia). Delle 476 clip di questo tipo del gioco una
sola supera un limite (la ciotola di snack mangiata da seduti: le braccia nei braccioli di una poltrona). Una clip fatta
per la seduta di un oggetto particolare (un separé, un trono, una sedia da interrogatorio: lo dice una parola del nome
o un attore della sua tabella IK) si prova invece su quell'oggetto, se è installato o fra i pacchetti dati; altrimenti
è elencata come non controllata. Una
registrazione trasformata in npz da `tools/rec2npz.py` si controlla allo stesso modo.

## Contribuire

I contributi sono benvenuti: vedi [CONTRIBUTING.md](CONTRIBUTING.md). La regola che tiene onesto il motore: ogni
modifica si verifica contro il gioco, al bit, e dice quale funzione del gioco riproduce.

## Licenza

MIT, vedi [LICENSE](LICENSE). MinHook (`third_party/minhook`) ha la sua licenza BSD. The Sims 3 e i suoi dati
appartengono ai rispettivi titolari dei diritti; nulla del gioco è incluso.

## Supporto

Se lo strumento ti è utile, puoi sostenere il lavoro su [Ko-fi](https://ko-fi.com/xsauroxplayer).
