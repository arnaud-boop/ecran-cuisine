"use strict";

// Page de l'écran de cuisine. Les heures sont toujours celles d'Oslo, quel que soit le
// réglage de la machine. Les données viennent du serveur local (/api/...).

const FUSEAU = "Europe/Oslo";
const RELECTURE_METEO_MS = 5 * 60 * 1000;
const RELECTURE_APRES_ERREUR_MS = 30 * 1000;
const RELECTURE_DEMARRAGE_MS = 3 * 1000;
const NB_HEURES_ACCUEIL = 6;
// Sur l'accueil, la météo du jour seulement : les jours suivants sont dans le détail.
const NB_JOURS_ACCUEIL = 1;

let derniereMeteo = null;

const formatHeure = new Intl.DateTimeFormat("fr-FR", {
  timeZone: FUSEAU,
  hour: "2-digit",
  minute: "2-digit",
});
const formatDate = new Intl.DateTimeFormat("fr-FR", {
  timeZone: FUSEAU,
  weekday: "long",
  day: "numeric",
  month: "long",
});
const formatPluie = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

function $(id) {
  return document.getElementById(id);
}

function element(balise, classe, texte) {
  const noeud = document.createElement(balise);
  if (classe) noeud.className = classe;
  if (texte !== undefined && texte !== null) noeud.textContent = texte;
  return noeud;
}

function majuscule(texte) {
  return texte.charAt(0).toUpperCase() + texte.slice(1);
}

// --- Horloge ---------------------------------------------------------------------------

function afficherHorloge() {
  const maintenant = new Date();
  $("horloge").textContent = formatHeure.format(maintenant);
  $("date").textContent = majuscule(formatDate.format(maintenant));
  setTimeout(afficherHorloge, 1000 - maintenant.getMilliseconds() + 10);
}

// --- Météo -----------------------------------------------------------------------------

function texteTemperature(valeur) {
  if (valeur === null || valeur === undefined) return "–";
  return `${valeur}°`.replace("-", "−");
}

function temperature(valeur, classe) {
  const noeud = element("span", classe, texteTemperature(valeur));
  if (valeur !== null && valeur !== undefined) {
    noeud.classList.add(valeur <= 0 ? "froid" : "chaud");
  }
  return noeud;
}

function textePluie(mm) {
  return mm > 0 ? `${formatPluie.format(mm)} mm` : "";
}

function pictogramme(point, classe) {
  const image = element("img", classe);
  image.alt = point.libelle || "";
  image.draggable = false;
  if (point.icone) {
    // Sans le fichier du pictogramme, on garde seulement le texte.
    image.addEventListener("error", () => {
      image.hidden = true;
    });
    image.src = point.icone;
  } else {
    image.hidden = true;
  }
  return image;
}

function afficherMaintenant(point) {
  const zone = $("meteo-maintenant");
  zone.replaceChildren();
  if (!point) return;

  const texte = element("div");
  texte.append(
    temperature(point.temperature, "meteo-temperature-grande"),
    element("div", "meteo-libelle", point.libelle),
  );

  const details = [];
  if (point.vent !== null && point.vent !== undefined) details.push(`Vent ${point.vent} m/s`);
  // Met.no donne la pluie et la neige ensemble, en mm d'eau.
  const pluie = textePluie(point.pluie);
  details.push(pluie ? `${pluie} dans l'heure` : "Sec dans l'heure");
  texte.append(element("div", "meteo-details", details.join(" · ")));

  zone.append(pictogramme(point, "meteo-icone-grande"), texte);
}

function afficherHeures(heures) {
  const liste = $("meteo-heures");
  liste.replaceChildren(
    ...heures.map((point) => {
      const ligne = element("li");
      ligne.append(
        element("span", "heure", point.heure),
        pictogramme(point),
        temperature(point.temperature, "temperature"),
        element("span", "pluie", textePluie(point.pluie)),
      );
      return ligne;
    }),
  );
}

function afficherJours(jours) {
  const liste = $("meteo-jours");
  liste.replaceChildren(
    ...jours.map((jour) => {
      const ligne = element("li");
      const temperatures = element("span", "temperatures");
      temperatures.append(temperature(jour.min), " / ", temperature(jour.max));
      ligne.append(
        element("span", "nom", jour.nom),
        pictogramme(jour),
        temperatures,
        element("span", "pluie", textePluie(jour.pluie)),
      );
      return ligne;
    }),
  );
}

function afficherMeteo(meteo) {
  $("meteo").dataset.etat = meteo.etat;
  $("meteo-etat").textContent = meteo.message;
  afficherMaintenant(meteo.maintenant);
  // L'accueil montre 6 heures et aujourd'hui ; la vue détaillée montre tout.
  afficherHeures((meteo.heures || []).slice(0, NB_HEURES_ACCUEIL));
  afficherJours((meteo.jours || []).slice(0, NB_JOURS_ACCUEIL));
  derniereMeteo = meteo;
  if (!$("vue-meteo").hidden) afficherDetailMeteo();
}

async function chargerMeteo() {
  let attente = RELECTURE_METEO_MS;
  try {
    const reponse = await fetch("/api/meteo", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const meteo = await reponse.json();
    afficherMeteo(meteo);
    // Au démarrage, le serveur attend encore sa première réponse de Met.no.
    if (meteo.etat === "attente") attente = RELECTURE_DEMARRAGE_MS;
  } catch (erreur) {
    // Le serveur local ne répond pas : on garde l'affichage et on réessaie bientôt.
    $("meteo").dataset.etat = "indisponible";
    $("meteo-etat").textContent = "Serveur local injoignable.";
    attente = RELECTURE_APRES_ERREUR_MS;
  }
  setTimeout(chargerMeteo, attente);
}

// --- Transports ------------------------------------------------------------------------

const RELECTURE_TRANSPORTS_MS = 30 * 1000;
const NB_DEPARTS_AFFICHES = 3;
const DEPART_PASSE_MS = 30 * 1000;
const COMPTE_A_REBOURS_MAX_MIN = 15; // au-delà, l'heure de départ ("12:42")

let dernierTransports = null;

function texteDepart(depart, maintenant) {
  const minutes = (Date.parse(depart.heure) - maintenant) / 60000;
  if (minutes < 1) return "< 1 min";
  if (minutes <= COMPTE_A_REBOURS_MAX_MIN) return `${Math.floor(minutes)} min`;
  return formatHeure.format(new Date(depart.heure));
}

function afficherSens(sens, maintenant) {
  const departs = sens.departs
    .filter((depart) => Date.parse(depart.heure) >= maintenant - DEPART_PASSE_MS)
    .slice(0, NB_DEPARTS_AFFICHES);
  if (departs.length === 0) return null;

  const ligne = element("li", "sens");
  const zoneDeparts = element("span", "departs");
  for (const depart of departs) {
    let classe = "depart";
    if (depart.annule) classe += " annule";
    else if (!depart.temps_reel) classe += " theorique";
    zoneDeparts.append(
      element("span", classe, depart.annule ? "Annulé" : texteDepart(depart, maintenant)),
    );
  }
  ligne.append(
    element("span", `numero mode-${sens.mode || "autre"}`, sens.ligne),
    element("span", "destination", sens.destination),
    zoneDeparts,
  );
  return ligne;
}

function afficherTransports() {
  const zone = $("transports-arrets");
  const donnees = dernierTransports;
  if (!donnees) return;
  const maintenant = Date.now();
  if (!$("vue-transports").hidden) afficherDetailTransports(maintenant);

  $("transports").dataset.etat = donnees.etat;
  $("transports-etat").textContent = donnees.message;

  if (donnees.arrets.length === 0) {
    zone.replaceChildren(element("h2", null, "Transports"));
    return;
  }
  zone.replaceChildren(
    ...donnees.arrets.map((arret) => {
      const bloc = element("div", "arret");
      bloc.append(element("h2", null, arret.nom));
      if (arret.introuvable) {
        bloc.append(element("p", "vide", "Arrêt inconnu d'Entur : vérifier son identifiant."));
        return bloc;
      }
      const lignes = arret.sens.map((sens) => afficherSens(sens, maintenant)).filter(Boolean);
      if (lignes.length === 0) {
        bloc.append(element("p", "vide", "Aucun départ dans les 2 prochaines heures."));
      } else {
        const liste = element("ul", "sens-liste");
        liste.append(...lignes);
        bloc.append(liste);
        if (liste.querySelector(".theorique")) {
          bloc.append(element("p", "legende", "En gris : heure de l'horaire, sans suivi en temps réel."));
        }
      }
      return bloc;
    }),
  );
}

async function chargerTransports() {
  let attente = RELECTURE_TRANSPORTS_MS;
  try {
    const reponse = await fetch("/api/transports", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    dernierTransports = await reponse.json();
    if (dernierTransports.etat === "attente") attente = RELECTURE_DEMARRAGE_MS;
    afficherTransports();
  } catch (erreur) {
    $("transports").dataset.etat = "indisponible";
    $("transports-etat").textContent = "Serveur local injoignable.";
  }
  setTimeout(chargerTransports, attente);
}

// --- Vues plein écran (détails, menu de la semaine, fiche recette) ---------------------

const pileDesVues = [];

function ouvrirVue(id) {
  const vue = $(id);
  if (pileDesVues.at(-1) !== vue) pileDesVues.push(vue);
  for (const autre of pileDesVues) autre.hidden = autre !== vue;
  vue.scrollTop = 0;
}

function fermerVue() {
  const vue = pileDesVues.pop();
  if (vue) vue.hidden = true;
  const precedente = pileDesVues.at(-1);
  if (precedente) precedente.hidden = false;
}

for (const bouton of document.querySelectorAll("[data-fermer]")) {
  bouton.addEventListener("click", fermerVue);
}

// Retour à l'accueil après 60 minutes sans toucher (D-020). Une fiche ouverte pendant la
// cuisine reste donc affichée jusque-là.
const RETOUR_ACCUEIL_MS = 60 * 60 * 1000;
let dernierToucher = Date.now();

for (const type of ["pointerdown", "keydown", "wheel"]) {
  document.addEventListener(type, () => {
    dernierToucher = Date.now();
  }, { passive: true });
}

setInterval(() => {
  if (pileDesVues.length > 0 && Date.now() - dernierToucher > RETOUR_ACCUEIL_MS) {
    while (pileDesVues.length > 0) fermerVue();
  }
}, 60 * 1000);

// --- Détail de la météo (toucher sur le bloc) ------------------------------------------

function ligneDetail(point, premiere) {
  const ligne = element("li");
  const pluie = textePluie(point.pluie);
  ligne.append(
    element("span", "detail-quand", premiere),
    pictogramme(point),
    element("span", "detail-libelle", point.libelle),
    element("span", "pluie", pluie),
  );
  return ligne;
}

function afficherDetailMeteo() {
  const meteo = derniereMeteo;
  if (!meteo) return;
  $("detail-meteo-etat").textContent = meteo.message;
  $("detail-heures").replaceChildren(
    ...(meteo.heures || []).map((point) => {
      const ligne = ligneDetail(point, point.heure);
      ligne.insertBefore(temperature(point.temperature, "detail-temperature"), ligne.children[2]);
      const vent = point.vent === null || point.vent === undefined ? "" : `${point.vent} m/s`;
      ligne.append(element("span", "detail-vent", vent));
      return ligne;
    }),
  );
  $("detail-jours").replaceChildren(
    ...(meteo.jours || []).map((jour) => {
      const ligne = ligneDetail(jour, jour.nom);
      const temperatures = element("span", "detail-temperature");
      temperatures.append(temperature(jour.min), " / ", temperature(jour.max));
      ligne.insertBefore(temperatures, ligne.children[2]);
      return ligne;
    }),
  );
}

$("meteo").addEventListener("click", () => {
  if (!derniereMeteo || !derniereMeteo.maintenant) return;
  afficherDetailMeteo();
  ouvrirVue("vue-meteo");
});

// --- Détail des départs (toucher sur le bloc) ------------------------------------------

function texteDans(depart, maintenant) {
  const minutes = (Date.parse(depart.heure) - maintenant) / 60000;
  return minutes < 1 ? "< 1 min" : `${Math.floor(minutes)} min`;
}

function afficherDetailTransports(maintenant) {
  const donnees = dernierTransports;
  if (!donnees) return;
  $("detail-transports-etat").textContent = donnees.message;
  $("detail-transports").replaceChildren(
    ...donnees.arrets.map((arret) => {
      const bloc = element("section", "detail-arret");
      bloc.append(element("h3", "vue-titre", arret.nom));
      for (const sens of arret.sens) {
        const departs = sens.departs.filter(
          (depart) => Date.parse(depart.heure) >= maintenant - DEPART_PASSE_MS,
        );
        if (departs.length === 0) continue;
        const titre = element("p", "detail-sens");
        titre.append(
          element("span", `numero mode-${sens.mode || "autre"}`, sens.ligne),
          element("span", "destination", sens.destination),
        );
        const liste = element("ul", "detail-departs");
        for (const depart of departs) {
          let classe = "detail-depart";
          if (depart.annule) classe += " annule";
          else if (!depart.temps_reel) classe += " theorique";
          const case_ = element("li", classe);
          case_.append(
            element("span", "detail-heure-depart", formatHeure.format(new Date(depart.heure))),
            element("span", "detail-dans", depart.annule ? "Annulé" : texteDans(depart, maintenant)),
          );
          liste.append(case_);
        }
        bloc.append(titre, liste);
      }
      return bloc;
    }),
    element("p", "legende", "En gris : heure de l'horaire, sans suivi en temps réel."),
  );
}

$("transports").addEventListener("click", () => {
  if (!dernierTransports || dernierTransports.arrets.length === 0) return;
  afficherDetailTransports(Date.now());
  ouvrirVue("vue-transports");
});

// --- Texte des fiches ------------------------------------------------------------------

// Un texte arrive en morceaux : {texte, gras, italique}. Rien n'est lu comme du HTML.
function texteRiche(morceaux, balise = "span", classe) {
  const noeud = element(balise, classe);
  for (const morceau of morceaux) {
    let cible = document.createTextNode(morceau.texte);
    if (morceau.italique) {
      const em = element("em");
      em.append(cible);
      cible = em;
    }
    if (morceau.gras) {
      const strong = element("strong");
      strong.append(cible);
      cible = strong;
    }
    noeud.append(cible);
  }
  return noeud;
}

function rendreBloc(bloc) {
  if (bloc.type === "paragraphe") return texteRiche(bloc.texte, "p");
  if (bloc.type === "liste" || bloc.type === "etapes") {
    const liste = element(bloc.type === "liste" ? "ul" : "ol");
    liste.append(...bloc.elements.map((morceaux) => texteRiche(morceaux, "li")));
    return liste;
  }
  if (bloc.type === "tableau") {
    const tableau = element("table");
    const tete = element("tr");
    tete.append(...bloc.entete.map((morceaux) => texteRiche(morceaux, "th")));
    tableau.append(tete);
    for (const ligne of bloc.lignes) {
      const rangee = element("tr");
      rangee.append(...ligne.map((morceaux) => texteRiche(morceaux, "td")));
      tableau.append(rangee);
    }
    return tableau;
  }
  return document.createTextNode("");
}

async function ouvrirFiche(plat) {
  $("fiche-titre").textContent = plat.titre;
  $("fiche-temps").textContent = plat.temps ? `${plat.jour} · ${plat.temps}` : plat.jour;
  const contenu = $("fiche-contenu");
  contenu.replaceChildren(element("p", "vide", "Chargement de la fiche…"));
  ouvrirVue("vue-fiche");
  if (!plat.slug) {
    contenu.replaceChildren(element("p", "vide", "Pas de fiche pour ce plat."));
    return;
  }
  try {
    const reponse = await fetch(`/api/recette?slug=${encodeURIComponent(plat.slug)}`, {
      cache: "no-store",
    });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const fiche = await reponse.json();
    if (fiche.titre) $("fiche-titre").textContent = fiche.titre;
    contenu.replaceChildren(
      ...fiche.sections.map((section) => {
        const zone = element("section", "fiche-section");
        if (section.titre) zone.append(element(section.niveau > 2 ? "h4" : "h3", null, section.titre));
        zone.append(...section.blocs.map(rendreBloc));
        return zone;
      }),
    );
  } catch (erreur) {
    contenu.replaceChildren(element("p", "vide", "Fiche introuvable pour l'instant."));
  }
}

// --- Dîner et menu de la semaine -------------------------------------------------------

const RELECTURE_REPAS_MS = 5 * 60 * 1000;

function boutonPlat(plat, classe) {
  const bouton = element("button", classe);
  bouton.type = "button";
  bouton.append(element("span", "plat-titre", plat.titre));
  if (plat.temps) bouton.append(element("span", "plat-temps", plat.temps));
  bouton.addEventListener("click", () => ouvrirFiche(plat));
  return bouton;
}

function afficherRepas(repas) {
  $("diner").dataset.etat = repas.etat;
  $("diner-etat").textContent = repas.message;
  $("bouton-menu").hidden = repas.semaine.length === 0;

  const zone = $("diner-contenu");
  if (repas.ce_soir) {
    zone.replaceChildren(boutonPlat(repas.ce_soir, "diner-plat"));
  } else if (repas.semaine.length > 0) {
    zone.replaceChildren(element("p", "vide", "Pas de plat prévu ce soir dans le menu."));
  } else {
    zone.replaceChildren();
  }

  $("menu-titre").textContent = repas.titre || "Menu de la semaine";
  $("menu-liste").replaceChildren(
    ...repas.semaine.map((plat) => {
      const ligne = element("li");
      if (plat.aujourdhui) ligne.classList.add("aujourdhui");
      if (plat.passe) ligne.classList.add("passe");
      const bouton = boutonPlat(plat, "menu-plat");
      bouton.prepend(element("span", "plat-jour", plat.jour));
      ligne.append(bouton);
      return ligne;
    }),
  );
}

async function chargerRepas() {
  let attente = RELECTURE_REPAS_MS;
  try {
    const reponse = await fetch("/api/repas", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const repas = await reponse.json();
    afficherRepas(repas);
    if (repas.etat === "attente") attente = RELECTURE_DEMARRAGE_MS;
  } catch (erreur) {
    $("diner").dataset.etat = "indisponible";
    $("diner-etat").textContent = "Serveur local injoignable.";
    attente = RELECTURE_APRES_ERREUR_MS;
  }
  setTimeout(chargerRepas, attente);
}

$("bouton-menu").addEventListener("click", () => ouvrirVue("vue-menu"));

// --- Démarrage -------------------------------------------------------------------------

// Écran tactile : pas de menu contextuel au toucher long.
document.addEventListener("contextmenu", (evenement) => evenement.preventDefault());

afficherHorloge();
chargerMeteo();
chargerTransports();
chargerRepas();
// Le compte à rebours avance entre deux lectures, sans nouvel appel au serveur.
setInterval(afficherTransports, 10 * 1000);
