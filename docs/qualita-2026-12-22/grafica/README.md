# JARVIS — Varianti grafiche del nucleo olografico

Tre varianti **realmente renderizzate**, autonome (un solo file HTML ciascuna, zero dipendenze
esterne, zero rete): si aprono con doppio clic in qualsiasi browser moderno.
`index.html` le mostra affiancate per il confronto, con link a tutto schermo.

Vincoli rispettati in tutte e tre:

- centro **bianco caldo** (cuore luminoso con texture interna e riflesso speculare);
- **concentriche 3D** (ellissi inclinate / inclinazione shader, ombre e gusci trasparenti);
- **filamenti organici** che emanano dal cuore, **microcomponenti** (chip sulle anelle),
  **circuiti** con nodi terminali, **segmenti radiali** e tacche;
- **profondità** (parallasse mouse, particelle/bokeh a più piani, fresnel sul vetro);
- **riflessi e trasparenze** (disco/sfera di vetro, luce che gira sulle anelle);
- **particelle**, **trasformazioni** per stato (riposo / ascolto / parla / pensa);
- **sincronia voce SIMULATA e dichiarata in pagina**: inviluppo di frase sintetico
  (sillabe + pause) che pilota cuore, filamenti, anelle e barre radiali.
  Nessun microfono, nessun audio reale: è una demo grafica, non va spacciata per voce vera.
- **Niente** atomo/orbite/grovigli poligonali; **niente** sidebar né bolle chat in voice mode:
  solo nucleo a tutto schermo, etichetta di stato e pulsanti di stato in basso.

## Le tre varianti

### A · Cuore Aureo — `variante-a-cuore-aureo.html` (Canvas 2D)
La più "strumento cinematografico". 7 concentriche ellittiche con inclinazione oscillante,
segmenti con luce rotante, tacche radiali, 44 filamenti con **impulsi luminosi che viaggiano**
dal cuore verso fuori, 16 circuiti arco+deviazione+nodo, 64 micro-chip, disco di vetro con
riflesso alto-sinistra, particelle lontane e vicine sfocate, 84 barre radiali di ampiezza.
Precisa, leggibile, dorata. Costo CPU basso, gira ovunque.

### B · Vetro Profondo — `variante-b-vetro-profondo.html` (WebGL / GLSL)
La più "ologramma da film". Shader dedicato: filamenti da **rumore frattale** che fluiscono,
concentriche procedurali con rotazione differenziale e tacche, circuiti e microcomponenti
generati in coordinate polari, **sfera di vetro** con fresnel freddo sul bordo (profondità),
riflessi speculari, aberrazione cromatica, tonemapping morbido, vignettatura.
Densa e luminosa; richiede WebGL (normale su PC/telefono moderni).

### C · Filamenti Vivi — `variante-c-filamenti-vivi.html` (Canvas 2D)
La più "viva". **150 fibre radiali** tipo iride/neuro con onde che corrono lungo ogni
filamento e punte luminose, tre gusci trasparenti concentrici in rotazione opposta,
micro-chip con piedini, circuiti tra le fibre, bokeh di profondità, spazzata di riflesso.
**Si apre e si chiude** a seconda dello stato (riposo chiuso → parla aperto): la
trasformazione più espressiva delle tre.

## Differenze in breve

| | A · Cuore Aureo | B · Vetro Profondo | C · Filamenti Vivi |
|---|---|---|---|
| Tecnica | Canvas 2D stratificato | WebGL shader GLSL | Canvas 2D organico |
| Carattere | Strumento preciso, dorato | Ologramma denso, vetro profondo | Organismo che respira |
| Filamenti | 44, con impulsi viaggianti | Frattali, fluiscono | 150 fibre con onde |
| Trasformazione stato | Ampiezza/respiro | Ampiezza/respiro | Apertura/chiusura + ampiezza |
| Peso | Leggero | GPU, medio | Medio (150 curve/frame) |

## Riferimenti studiati (online)

- **Animal Logic, JARVIS in *Avengers: Age of Ultron***: dopo una prima versione
  "rettilinea a moduli", JARVIS fu ridisegnato con **base sferica, cuore centrale e anelli
  rotanti**, con codice/dati che si muovono **tra i layer degli anelli**; il moto è
  **guidato dalla waveform del dialogo** (quando parla, dati e anelli vibrano/animano
  diversamente). È il riferimento diretto per cuore + concentriche + sincronia voce.
  https://www.awn.com/vfxworld/animal-logic-gets-graphic-avengers-age-ultron
- **Perception (studio FUI di *Iron Man 2* e MCU)**: interfacce olografiche come
  "vetro trasparente" con profondità cinematografica ed emozione, sofisticate ma
  leggibili e logiche; progettate per sembrare generazioni avanti restando familiari.
  https://www.engadget.com/2015-12-14-perception-ui-design.html ·
  https://www.sciof.fi/marvel-movie-tech-design-perception/
- **FUI / Synthetic Cinematography**: definizione del craft (HUD, holo-table, visori) e
  studi di riferimento (Perception, Cantina Creative, Jayse Hansen).
  https://tothecut.com/atlas/fui-synthetic/

Nota onesta: nei film è un effetto visivo renderizzato offline; qui è tempo reale nel
browser. L'obiettivo è la stessa *sensazione* (cuore caldo, anelli vivi, vetro, profondità),
non la copia frame-per-frame di un fotogramma Marvel.

## Screenshot / video

Vedi i file `screenshot-*.png` ed eventuali `video-*.mp4` (circa 7 s, 960×600) in questa cartella:
sono catture reali delle pagine qui sopra (stato "parla", voce simulata).
Se mancano, il motivo è dichiarato nella consegna: le pagine restano apribili e
verificabili direttamente da `index.html`.
