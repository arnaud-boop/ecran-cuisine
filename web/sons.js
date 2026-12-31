"use strict";

// Les trois sons proposés pour la sonnerie des minuteurs (4o, D-049). Le choix se fait en les
// écoutant (/sons.html). Ils sont fabriqués ici, nombre par nombre : aucun fichier, aucune
// licence. Chaque son a un motif, répété pendant les 3 premières minutes de la sonnerie, et
// un rappel court, joué ensuite chaque minute jusqu'à 15 minutes (app.js, planifierSonnerie).
// Dans Tavla, ?son=2 ou ?son=3 dans l'adresse choisit un autre son que le premier.

// Une note : début et durée en secondes, fréquence en Hz, partiels [multiple de la
// fréquence, force], décroissance en secondes (0 : son tenu, comme un bip).
const SONS_MINUTEUR = [
  {
    nom: "Cloche",
    description: "Deux coups, aigu puis grave, toutes les 2 secondes",
    motif: 2.0,
    rappel: 1.9,
    notes: [
      { debut: 0, duree: 1.4, frequence: 1318.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] },
      { debut: 0.55, duree: 1.3, frequence: 1046.5, decroissance: 0.45, partiels: [[1, 1], [2, 0.45], [3, 0.2], [4.2, 0.12]] },
    ],
  },
  {
    nom: "Bips",
    description: "Quatre bips aigus, comme un minuteur de cuisine",
    motif: 1.5,
    rappel: 1.0,
    notes: [0, 0.2, 0.4, 0.6].map((debut) => ({ debut, duree: 0.1, frequence: 2400, decroissance: 0, partiels: [[1, 1]] })),
  },
  {
    nom: "Trois notes",
    description: "Trois notes qui montent, comme un xylophone",
    motif: 2.0,
    rappel: 1.4,
    notes: [1046.5, 1318.5, 1568].map((frequence, rang) => ({
      debut: rang * 0.18, duree: 0.9, frequence, decroissance: 0.3, partiels: [[1, 1], [4, 0.12], [10, 0.03]],
    })),
  },
];

const ATTAQUE_S = 0.004; // montée du son au début d'une note : pas de claquement
const RELACHE_S = 0.02; // descente à la fin d'une note
const CRETE = 0.9; // les trois sons ont la même force maximale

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

// Le son numéro 1, 2 ou 3 (le premier si le numéro est inconnu), prêt à jouer.
function fabriquerSon(contexte, numero) {
  const son = SONS_MINUTEUR[numero - 1] || SONS_MINUTEUR[0];
  return { nom: son.nom, motif: fabriquerTampon(contexte, son, son.motif), rappel: fabriquerTampon(contexte, son, son.rappel) };
}
