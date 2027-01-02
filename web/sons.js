"use strict";

// Le son de la sonnerie des minuteurs : "Cloche", deux coups, aigu puis grave (D-052). Il est
// fabriqué ici, nombre par nombre : aucun fichier, aucune licence. Il a un motif, répété pendant
// les 3 premières minutes de la sonnerie, et un rappel court, joué ensuite chaque minute
// jusqu'à 15 minutes (app.js, planifierSonnerie).

// Une note : début et durée en secondes, fréquence en Hz, partiels [multiple de la
// fréquence, force], décroissance en secondes.
const CLOCHE = {
  nom: "Cloche",
  motif: 2.0,
  rappel: 1.9,
  notes: [
    { debut: 0, duree: 1.4, frequence: 1318.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] },
    { debut: 0.55, duree: 1.3, frequence: 1046.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] },
  ],
};

const ATTAQUE_S = 0.004; // montée du son au début d'une note : pas de claquement
const RELACHE_S = 0.02; // descente à la fin d'une note
const CRETE = 0.9; // la force maximale du son

function fabriquerTampon(contexte, son, longueur) {
  const frequence = contexte.sampleRate;
  const tampon = contexte.createBuffer(1, Math.round(longueur * frequence), frequence);
  const donnees = tampon.getChannelData(0);
  for (const note of son.notes) {
    const debut = Math.round(note.debut * frequence);
    const fin = Math.min(donnees.length, Math.round((note.debut + note.duree) * frequence));
    for (let i = debut; i < fin; i += 1) {
      const t = (i - debut) / frequence;
      let enveloppe = Math.min(1, t / ATTAQUE_S, (fin - i) / frequence / RELACHE_S);
      if (note.decroissance) enveloppe *= Math.exp(-t / note.decroissance);
      let valeur = 0;
      for (const [multiple, force] of note.partiels) valeur += force * Math.sin(2 * Math.PI * note.frequence * multiple * t);
      donnees[i] += enveloppe * valeur;
    }
  }
  let crete = 0;
  for (const valeur of donnees) crete = Math.max(crete, Math.abs(valeur));
  if (crete > 0) for (let i = 0; i < donnees.length; i += 1) donnees[i] *= CRETE / crete;
  return tampon;
}

// La cloche, prête à jouer.
function fabriquerSon(contexte) {
  return { nom: CLOCHE.nom, motif: fabriquerTampon(contexte, CLOCHE, CLOCHE.motif), rappel: fabriquerTampon(contexte, CLOCHE, CLOCHE.rappel) };
}
