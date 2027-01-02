"use strict";

// Tavla, la page de l'écran de cuisine. Les heures sont toujours celles d'Oslo, quel que
// soit le réglage de la machine. Les données viennent du serveur local (/api/...).
// Navigation (D-036) : l'accueil, une vue à la fois, un panneau au plus, et la barre du
// bas, toujours visible.

const FUSEAU = "Europe/Oslo";
const RELECTURE_APRES_ERREUR_MS = 30 * 1000;
const RELECTURE_DEMARRAGE_MS = 3 * 1000;

const formatHeure = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, hour: "2-digit", minute: "2-digit" });
const formatDate = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, weekday: "long", day: "numeric", month: "long" });
const formatJourCourt = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, weekday: "short" });
const formatNumeroDuJour = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, day: "numeric" });
const formatPluie = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

function $(id) {
  return document.getElementById(id);
}

// Espace insécable entre un nombre et son unité ("190 °C", "20 h", "10 min") et après
// "dès" (D-042) : sans elle, l'unité part seule à la ligne. Vaut pour tous les textes
// affichés, fiches recettes et agenda compris. Les mots comptés ("11 ingrédients",
// "8 arrêts") l'ont aussi, seulement dans les textes écrits par la page. Pour l'affichage
// seulement : ce qui est envoyé au serveur (un article, son retrait) garde ses espaces.
const UNITES = "°C|°|degrés?|h|min|minutes?|heures?|secondes?|s|mm|cm|km/h|km|m/s|m|mg|kg|g|grammes?|dl|cl|ml|l|L|litres?|%";
const AVANT_UNITE = new RegExp(`(\\d)[ \\u202f](?=(?:${UNITES})(?![\\p{L}\\d]))`, "gu");
const APRES_DES = /(^|[^\p{L}])(dès) /giu;

function insecables(texte) {
  return String(texte).replace(AVANT_UNITE, "$1\u00a0").replace(APRES_DES, "$1$2\u00a0");
}

function element(balise, classe, texte) {
  const noeud = document.createElement(balise);
  if (classe) noeud.className = classe;
  if (texte !== undefined && texte !== null) noeud.textContent = insecables(texte);
  return noeud;
}

function bouton(classe, texte, action) {
  const noeud = element("button", classe, texte);
  noeud.type = "button";
  if (action) noeud.addEventListener("click", action);
  return noeud;
}

// Une icône de l'écran : un <symbol> du haut de index.html.
function icone(nom, classe) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  if (classe) svg.setAttribute("class", classe);
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${nom}`);
  svg.append(use);
  return svg;
}

function majuscule(texte) {
  return texte.charAt(0).toUpperCase() + texte.slice(1);
}

// Message technique (D-036) : rien quand tout va bien. Une donnée ancienne : le message
// en gris. Une donnée qui manque : le message avec un triangle rouge.
function messageTechnique(noeud, etat, message) {
  noeud.replaceChildren();
  if (!["ancienne", "indisponible", "reglage", "injoignable"].includes(etat) || !message) return;
  if (etat !== "ancienne") noeud.append(icone("i-alerte"));
  noeud.append(document.createTextNode(message));
}

const SERVEUR_INJOIGNABLE = "Serveur local injoignable.";

// --- Mise à l'échelle : l'écran de référence remplit la fenêtre ------------------------

// Portrait par défaut (D-014), quelle que soit la forme de la fenêtre : sur le Mac,
// l'écran de cuisine apparaît au milieu, à sa forme réelle. Le paysage seulement si
// l'adresse le demande : http://127.0.0.1:8765/?sens=paysage
const PAYSAGE = new URLSearchParams(window.location.search).get("sens") === "paysage";

function ajusterEchelle() {
  const ecran = $("ecran");
  const paysage = PAYSAGE;
  const changement = ecran.classList.contains("paysage") !== paysage;
  ecran.classList.toggle("paysage", paysage);
  const largeur = paysage ? 1920 : 1200;
  const hauteur = paysage ? 1200 : 1920;
  const echelle = Math.min(window.innerWidth / largeur, window.innerHeight / hauteur);
  const x = (window.innerWidth - largeur * echelle) / 2;
  const y = (window.innerHeight - hauteur * echelle) / 2;
  ecran.style.transform = `translate(${x}px, ${y}px) scale(${echelle})`;
  if (changement) afficherAgendaAccueil();
}

window.addEventListener("resize", ajusterEchelle);

// --- Jour et nuit selon le soleil (D-038, D-039) ---------------------------------------

// Les heures du lever et du coucher viennent du serveur, qui les calcule sans réseau.
// Le fondu dure 30 minutes : de 15 minutes avant à 15 minutes après l'heure.
// Pour voir les deux apparences sans attendre, l'adresse peut les forcer :
//   ?apparence=jour, ?apparence=nuit, ou ?apparence=passage (fondus d'une minute,
//   du jour à la nuit puis de la nuit au jour, en boucle).
const FONDU_MS = 30 * 60 * 1000;
const BASCULE_DES_TEXTES = 0.55; // les textes basculent à 55 % du fondu
const RELECTURE_SOLEIL_MS = 60 * 60 * 1000;
const APPARENCE_FORCEE = ["jour", "nuit", "passage"].find(
  (nom) => nom === new URLSearchParams(window.location.search).get("apparence"),
) || null;

let soleil = null; // { auDebut, passages: [{ moment (ms), vers }] }
let fonduVers = null;
let finDuFondu = null;
let fondu = null; // le fondu en cours : { vers, debut, duree, mur, perf }
const DERIVE_FONDU_MS = 2000;

function apparence() {
  return document.documentElement.dataset.apparence;
}

function changerApparence(nom) {
  document.documentElement.dataset.apparence = nom;
}

// Fondu vers une apparence. Il a commencé à "debut" (ms) et dure "duree" en tout. À tout
// moment, les couleurs sont celles de l'heure qu'il est, même s'il est lancé en retard
// (écran réveillé au milieu du fondu) : il repart des couleurs d'avant le fondu, le fond avec
// un délai négatif (il commence là où il en serait), et les textes déjà basculés si l'heure
// de la bascule est passée. Avant, le fond repartait du début et les textes basculaient tout
// de suite : texte de nuit sur fond de jour, illisible jusqu'à la fin du fondu.
function lancerFondu(vers, debut, duree) {
  const html = document.documentElement;
  const maintenant = Date.now();
  const reste = Math.max(1000, debut + duree - maintenant);
  // Les couleurs d'avant le fondu, sans transition.
  arreterLesTransitions();
  html.classList.remove("fondu-lisible");
  changerApparence(vers === "jour" ? "nuit" : "jour");
  getComputedStyle(html).getPropertyValue("--fond");
  html.style.setProperty("--duree", `${duree}ms`);
  html.style.setProperty("--avance", `${-Math.max(0, maintenant - debut)}ms`);
  html.style.setProperty("--retard", `${debut + duree * BASCULE_DES_TEXTES - 500 - maintenant}ms`);
  html.classList.add("fondu-lisible");
  getComputedStyle(html).getPropertyValue("--fond"); // le navigateur note les couleurs de départ
  changerApparence(vers);
  fonduVers = vers;
  // L'heure de la machine et celle de la page, pour voir si le fondu a été suspendu.
  fondu = { vers, debut, duree, mur: maintenant, perf: performance.now() };
  clearTimeout(finDuFondu);
  finDuFondu = setTimeout(terminerFondu, reste + 1500);
}

// Les couleurs vont tout de suite à leur valeur finale. Retirer la classe ne suffit pas :
// Chrome laisse continuer une transition déjà partie (vu le 31/12/2026).
function arreterLesTransitions() {
  for (const animation of document.documentElement.getAnimations()) animation.cancel();
}

function terminerFondu() {
  clearTimeout(finDuFondu);
  arreterLesTransitions();
  document.documentElement.classList.remove("fondu-lisible");
  fonduVers = null;
  fondu = null;
}

// Veille de la machine pendant un fondu : la page et ses transitions se sont arrêtées, mais
// pas l'heure. Les couleurs sont alors restées en arrière.
function fonduSuspendu() {
  if (!fondu) return false;
  const derive = Date.now() - fondu.mur - (performance.now() - fondu.perf);
  return Math.abs(derive) > DERIVE_FONDU_MS;
}

// Apparence hors fondu : celle du dernier passage avant ce moment.
function apparenceDuSoleil(moment) {
  let nom = soleil.auDebut;
  for (const passage of soleil.passages) if (passage.moment <= moment) nom = passage.vers;
  return nom;
}

function passageEnCours(moment) {
  return soleil.passages.find((passage) => Math.abs(moment - passage.moment) <= FONDU_MS / 2);
}

function suivreLeSoleil(auChargement) {
  if (!soleil || APPARENCE_FORCEE) return;
  const maintenant = Date.now();
  // Fondu suspendu par une veille : repris là où il en serait, ou terminé s'il est fini.
  if (fonduSuspendu()) {
    const { vers, debut, duree } = fondu;
    if (maintenant < debut + duree) lancerFondu(vers, debut, duree);
    else terminerFondu();
  }
  const passage = passageEnCours(maintenant);
  if (passage && auChargement) {
    // Page chargée pendant un fondu : directement l'apparence vers laquelle il va.
    changerApparence(passage.vers);
  } else if (passage) {
    if (apparence() !== passage.vers && fonduVers !== passage.vers) {
      lancerFondu(passage.vers, passage.moment - FONDU_MS / 2, FONDU_MS);
    }
  } else if (!fonduVers && apparenceDuSoleil(maintenant) !== apparence()) {
    changerApparence(apparenceDuSoleil(maintenant));
  }
}

async function chargerSoleil() {
  let attente = RELECTURE_SOLEIL_MS;
  try {
    const reponse = await fetch("/api/soleil", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const donnees = await reponse.json();
    const premier = soleil === null;
    soleil = {
      auDebut: donnees.au_debut,
      passages: donnees.passages.map((passage) => ({ moment: Date.parse(passage.moment), vers: passage.vers })),
    };
    suivreLeSoleil(premier);
  } catch (erreur) {
    attente = RELECTURE_APRES_ERREUR_MS; // on garde l'apparence actuelle
  }
  setTimeout(chargerSoleil, attente);
}

// Démonstration du passage : fondus d'une minute, séparés de 20 secondes.
function montrerLePassage() {
  const DUREE_MS = 60 * 1000;
  const PAUSE_MS = 20 * 1000;
  const suivant = () => {
    lancerFondu(apparence() === "jour" ? "nuit" : "jour", Date.now(), DUREE_MS);
    setTimeout(suivant, DUREE_MS + PAUSE_MS);
  };
  changerApparence("jour");
  setTimeout(suivant, 5000);
}

function demarrerApparence() {
  if (APPARENCE_FORCEE === "jour" || APPARENCE_FORCEE === "nuit") {
    changerApparence(APPARENCE_FORCEE);
  } else if (APPARENCE_FORCEE === "passage") {
    montrerLePassage();
  } else {
    chargerSoleil();
    setInterval(() => suivreLeSoleil(false), 30 * 1000);
  }
}

// --- Navigation : pages, panneaux et barre du bas --------------------------------------

const navigation = { page: "accueil", panneau: null };

function ouvrirPage(nom) {
  fermerPanneau();
  // Quitter l'Agenda ferme l'ajout d'un événement ; la saisie commencée reste (4q).
  if (nom !== "agenda") quitterLaVueAgenda();
  for (const page of document.querySelectorAll(".page")) page.hidden = page.dataset.page !== nom;
  navigation.page = nom;
  $(`page-${nom}`).scrollTop = 0;
  if (nom === "accueil") {
    afficherAgendaAccueil();
    ajusterPlat();
  }
  if (nom !== "tram") clearTimeout(minuterieSchema);
  mettreAJourBarre();
}

function ouvrirPanneau(id) {
  if (navigation.panneau && navigation.panneau !== id) $(navigation.panneau).hidden = true;
  navigation.panneau = id;
  $(id).hidden = false;
  $(id).scrollTop = 0;
  $("voile").hidden = false;
  mettreAJourBarre();
}

function fermerPanneau() {
  if (navigation.panneau) $(navigation.panneau).hidden = true;
  navigation.panneau = null;
  $("voile").hidden = true;
  mettreAJourBarre();
}

function retourAccueil() {
  // Deux touchers de suite sur "Accueil" ne font rien de plus.
  if (navigation.page === "accueil" && !navigation.panneau) return;
  ouvrirPage("accueil");
}

function mettreAJourBarre() {
  for (const case_ of document.querySelectorAll(".barre .case")) {
    const nom = case_.dataset.case;
    let actif = false;
    if (nom === "radio") actif = navigation.panneau === "panneau-radio";
    else if (nom === "minuteur") actif = navigation.panneau === "panneau-minuteur";
    else if (nom === "eteindre") actif = navigation.panneau === "panneau-quitter";
    else if (nom === "accueil" || nom === "courses") actif = navigation.page === nom && !navigation.panneau;
    case_.classList.toggle("actif", actif);
  }
}

$("voile").addEventListener("click", fermerPanneau);
// Le bouton "Accueil" en haut de chaque vue.
for (const retour of document.querySelectorAll("[data-accueil]")) {
  retour.addEventListener("click", retourAccueil);
}
for (const fermer of document.querySelectorAll("[data-fermer-panneau]")) {
  fermer.addEventListener("click", fermerPanneau);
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
  if (Date.now() - dernierToucher > RETOUR_ACCUEIL_MS) retourAccueil();
}, 60 * 1000);

// --- Horloge ---------------------------------------------------------------------------

function afficherHorloge() {
  const maintenant = new Date();
  $("heure").textContent = formatHeure.format(maintenant);
  // La même heure dans le bloc de retour en haut des vues.
  for (const heure of document.querySelectorAll(".heure-retour")) heure.textContent = $("heure").textContent;
  $("date").textContent = majuscule(formatDate.format(maintenant));
  // Le temps qui reste des minuteurs avance avec l'horloge.
  afficherMinuteurs();
  // L'ajout d'un événement dit "déjà passé" et "demain" selon l'heure : revu chaque minute.
  suivreLHeureDansLAjout();
  setTimeout(afficherHorloge, 1000 - maintenant.getMilliseconds() + 10);
}

// --- Météo -----------------------------------------------------------------------------

const RELECTURE_METEO_MS = 5 * 60 * 1000;
let derniereMeteo = null;

function texteTemperature(valeur) {
  if (valeur === null || valeur === undefined) return "–";
  return `${valeur}°`.replace("-", "−");
}

function temperature(valeur, classe) {
  const noeud = element("span", classe, texteTemperature(valeur));
  if (valeur !== null && valeur !== undefined) noeud.classList.add(valeur <= 0 ? "froid" : "chaud");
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

function afficherMeteoAccueil(meteo) {
  const zone = $("meteo-resume");
  const message = element("p", "message-donnee");
  messageTechnique(message, meteo.etat, meteo.message);
  const point = meteo.maintenant;
  if (!point) {
    zone.replaceChildren(message);
    return;
  }
  const maintenant = element("div", "meteo-maintenant");
  maintenant.append(pictogramme(point), temperature(point.temperature, "temp"));

  const jour = element("div", "meteo-jour");
  const aujourdhui = (meteo.jours || [])[0];
  if (aujourdhui) {
    const extremes = element("span");
    extremes.append(
      element("span", "discret", "Max"), " ", temperature(aujourdhui.max), " ",
      element("span", "discret", "Min"), " ", temperature(aujourdhui.min),
    );
    jour.append(extremes);
    // Une seule information de pluie ou de neige : l'heure où elle commence, sinon la
    // quantité du jour.
    const debut = meteo.precipitation;
    const pluie = textePluie(aujourdhui.pluie);
    if (debut) {
      jour.append(element("span", "pluie", `${majuscule(debut.sorte)}${debut.demain ? " demain" : ""} dès ${debut.heure}`));
    } else if (pluie) {
      jour.append(element("span", "pluie", `${pluie} aujourd'hui`));
    }
  }
  zone.replaceChildren(maintenant, jour, message);
}

function afficherVueMeteo() {
  const meteo = derniereMeteo;
  if (!meteo) return;
  messageTechnique($("meteo-message"), meteo.etat, meteo.message);

  const point = meteo.maintenant;
  const grand = $("meteo-grand");
  if (point) {
    const details = [];
    if (point.vent !== null && point.vent !== undefined) details.push(`Vent ${point.vent} m/s`);
    // Met.no donne la pluie et la neige ensemble, en mm d'eau.
    const pluie = textePluie(point.pluie);
    details.push(pluie ? `${pluie} dans l'heure` : "sec dans l'heure");
    const texte = element("div", "meteo-mots");
    texte.append(element("div", "libelle", point.libelle), element("div", "discret", details.join(" · ")));
    grand.replaceChildren(pictogramme(point), temperature(point.temperature, "temp"), texte);
  } else {
    grand.replaceChildren();
  }

  const nombre = $("ecran").classList.contains("paysage") ? 12 : 8;
  $("meteo-heures").replaceChildren(
    ...(meteo.heures || []).slice(0, nombre).map((heure) => {
      const ligne = element("li");
      ligne.append(
        element("span", "h", heure.heure),
        pictogramme(heure),
        temperature(heure.temperature),
        element("span", "mm", textePluie(heure.pluie)),
      );
      return ligne;
    }),
  );

  const tableau = $("meteo-jours");
  const tete = element("thead");
  const titres = element("tr");
  titres.append(
    ...["", "Nuit", "Matin", "Après-midi", "Soir", "Max / min", "Pluie"].map((texte) => element("th", null, texte)),
  );
  tete.append(titres);
  const corps = element("tbody");
  for (const jour of meteo.jours || []) {
    const ligne = element("tr");
    ligne.append(element("td", null, jour.nom));
    // Quatre périodes : nuit, matin, après-midi, soir. Une période passée reste vide.
    for (const periode of jour.periodes || [null, null, null, null]) {
      const cellule = element("td");
      if (periode) cellule.append(pictogramme(periode));
      ligne.append(cellule);
    }
    const extremes = element("td");
    extremes.append(temperature(jour.max), " / ", temperature(jour.min));
    ligne.append(extremes, element("td", "mm", textePluie(jour.pluie)));
    corps.append(ligne);
  }
  tableau.replaceChildren(tete, corps);
}

function afficherMeteo(meteo) {
  derniereMeteo = meteo;
  afficherMeteoAccueil(meteo);
  if (navigation.page === "meteo") afficherVueMeteo();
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
    const meteo = { ...(derniereMeteo || {}), etat: "injoignable", message: SERVEUR_INJOIGNABLE };
    afficherMeteo(meteo);
    attente = RELECTURE_APRES_ERREUR_MS;
  }
  setTimeout(chargerMeteo, attente);
}

$("zone-meteo").addEventListener("click", () => {
  if (!derniereMeteo || !derniereMeteo.maintenant) return;
  ouvrirPage("meteo");
  afficherVueMeteo();
});

// --- Tram : zone de l'accueil ----------------------------------------------------------

const RELECTURE_TRANSPORTS_MS = 30 * 1000;
const DEPART_PASSE_MS = 30 * 1000;
const NB_DEPARTS_ACCUEIL = 2; // D-036 : deux départs par sens sur l'accueil
const NB_DEPARTS_VUE = 5; // D-036 : les 5 prochains départs par sens dans la vue Tram

let dernierTransports = null;

function departsAVenir(sens, maintenant, nombre) {
  return sens.departs.filter((depart) => Date.parse(depart.heure) >= maintenant - DEPART_PASSE_MS).slice(0, nombre);
}

// Toujours en minutes (D-036).
function texteMinutes(heure, maintenant) {
  const minutes = (Date.parse(heure) - maintenant) / 60000;
  return minutes < 1 ? "< 1\u00a0min" : `${Math.floor(minutes)}\u00a0min`;
}

function pastilleTram(lignes, classe) {
  const pastille = element("span", classe || "pastille-tram");
  pastille.append(icone("i-tram"), document.createTextNode(lignes.join(" · ")));
  return pastille;
}

function lignesDe(arret) {
  return [...new Set(arret.sens.map((sens) => sens.ligne))];
}

function etatDuTrafic(trafic) {
  if (!trafic) return null;
  if (trafic.normal) {
    const ligne = element("div", "etat-trafic ok");
    ligne.append(icone("i-ok"), document.createTextNode("Trafic normal"));
    return ligne;
  }
  const autres = trafic.titres.length - 1;
  const ligne = element("div", "etat-trafic alerte");
  ligne.append(
    icone("i-alerte"),
    element("span", null, `Perturbation : ${trafic.titres[0]}${autres > 0 ? ` (+${autres})` : ""}`),
  );
  return ligne;
}

function afficherTramAccueil() {
  const donnees = dernierTransports;
  const zone = $("zone-tram");
  if (!donnees) return;
  const message = element("p", "message-donnee");
  messageTechnique(message, donnees.etat, donnees.message);

  const arret = donnees.arrets[0];
  if (!arret) {
    zone.replaceChildren(message);
    return;
  }
  const titre = element("div", "tram-titre");
  titre.append(pastilleTram(lignesDe(arret)), element("span", "arret", arret.nom));
  const contenu = [titre];

  if (arret.introuvable) {
    const erreur = element("p", "message-donnee");
    messageTechnique(erreur, "reglage", "Arrêt inconnu d'Entur : vérifier son identifiant.");
    contenu.push(erreur);
  } else {
    const maintenant = Date.now();
    for (const sens of arret.sens) {
      const departs = departsAVenir(sens, maintenant, NB_DEPARTS_ACCUEIL);
      if (departs.length === 0) continue;
      const ligne = element("div", "tram-sens");
      ligne.append(element("span", "dest", sens.destination));
      departs.forEach((depart, rang) => {
        let classe = rang === 0 ? "min" : "min second";
        if (depart.annule) classe += " annule";
        else if (!depart.temps_reel) classe += " horaire";
        ligne.append(element("span", classe, depart.annule ? "Annulé" : texteMinutes(depart.heure, maintenant)));
      });
      contenu.push(ligne);
    }
    if (contenu.length === 1 && donnees.etat !== "pause") {
      contenu.push(element("p", "vide", "Aucun départ prévu pour l'instant."));
    }
    const trafic = etatDuTrafic(donnees.trafic);
    if (trafic) contenu.push(trafic);
  }
  contenu.push(message);
  zone.replaceChildren(...contenu);
}

function afficherTransports() {
  afficherTramAccueil();
  if (navigation.page === "tram") afficherVueTram();
}

async function chargerTransportsUneFois() {
  try {
    const reponse = await fetch("/api/transports", { cache: "no-store" });
    if (!reponse.ok) return;
    dernierTransports = await reponse.json();
    afficherTransports();
  } catch (erreur) {
    // La relecture régulière prendra le relais.
  }
}

async function chargerTransports() {
  let attente = RELECTURE_TRANSPORTS_MS;
  try {
    const reponse = await fetch("/api/transports", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    dernierTransports = await reponse.json();
    if (dernierTransports.etat === "attente") attente = RELECTURE_DEMARRAGE_MS;
  } catch (erreur) {
    dernierTransports = {
      ...(dernierTransports || { arrets: [], trafic: null }),
      etat: "injoignable",
      message: SERVEUR_INJOIGNABLE,
    };
  }
  afficherTransports();
  setTimeout(chargerTransports, attente);
}

$("zone-tram").addEventListener("click", () => {
  if (!dernierTransports || dernierTransports.arrets.length === 0) return;
  dernierParcours = null;
  ouvrirPage("tram");
  afficherVueTram();
  chargerSchema();
});

// --- Vue Tram : départs, messages et schéma de la ligne (D-033) ------------------------

const RELECTURE_SCHEMA_MS = 30 * 1000;
// Au-delà, la partie éloignée de la ligne est resserrée. Six en paysage (design.md,
// section 8), moins si la place manque encore.
const NB_ARRETS_DU_SCHEMA = PAYSAGE ? 6 : 10;

let dernierParcours = null;
let minuterieSchema = null;

// Le sens d'un départ, d'après les terminus du schéma : vers le haut ou vers le bas.
function flecheDuSens(destination) {
  const ligne = dernierParcours && dernierParcours.lignes[0];
  if (!ligne || ligne.arrets.length === 0) return null;
  if (destination === ligne.arrets[0]) return "i-haut";
  if (destination === ligne.arrets[ligne.arrets.length - 1]) return "i-bas";
  return null;
}

function afficherVueTram() {
  const donnees = dernierTransports;
  if (!donnees || donnees.arrets.length === 0) return;
  const premier = donnees.arrets[0];
  $("tram-titre").replaceChildren(pastilleTram(lignesDe(premier), "pastille-tram grande"), element("span", "nom-arret", premier.nom));
  messageTechnique($("tram-message"), donnees.etat, donnees.message);

  const maintenant = Date.now();
  const droite = [];
  // Messages de perturbation, en anglais (D-033), une seule fois chacun. Regroupés : en
  // paysage, ils prennent toute la largeur au-dessus des deux sens.
  const messages = element("div", "messages-trafic");
  const vus = new Set();
  for (const message of donnees.arrets.flatMap((arret) => arret.messages || [])) {
    if (vus.has(message.titre)) continue;
    vus.add(message.titre);
    const bloc = element("div", "message-trafic");
    const titre = element("div", "message-titre");
    titre.append(icone("i-alerte"), document.createTextNode(insecables(message.titre)));
    bloc.append(titre);
    if (message.texte) bloc.append(element("p", null, message.texte));
    messages.append(bloc);
  }
  if (messages.children.length > 0) droite.push(messages);
  for (const arret of donnees.arrets) {
    if (donnees.arrets.length > 1) droite.push(element("h2", "arret-titre", arret.nom));
    const plusieursLignes = lignesDe(arret).length > 1;
    for (const sens of arret.sens) {
      const departs = departsAVenir(sens, maintenant, NB_DEPARTS_VUE);
      if (departs.length === 0) continue;
      const titre = element("h2", "sens-titre");
      const fleche = flecheDuSens(sens.destination);
      if (fleche) titre.append(icone(fleche));
      if (plusieursLignes) titre.append(pastilleTram([sens.ligne]));
      titre.append(element("span", "sens-nom", `Vers ${sens.destination}`));
      const liste = element("ul", "departs");
      for (const depart of departs) {
        const ligne = element("li", depart.annule ? "annule" : depart.temps_reel ? "" : "horaire");
        ligne.append(
          element("span", "d-heure", formatHeure.format(new Date(depart.heure))),
          element("span", "d-min", depart.annule ? "Annulé" : texteMinutes(depart.heure, maintenant)),
        );
        if (!depart.annule && !depart.temps_reel) ligne.append(element("span", "d-note", "horaire"));
        liste.append(ligne);
      }
      // Un bloc par sens : les deux sens côte à côte en paysage.
      const bloc = element("div", "sens");
      bloc.append(titre, liste);
      droite.push(bloc);
    }
  }
  // Relu toutes les 10 secondes : le cadre des messages garde l'endroit où on lisait.
  const ancien = $("tram-droite").querySelector(".messages-trafic");
  const defilement = ancien ? ancien.scrollTop : 0;
  $("tram-droite").replaceChildren(...droite);
  if (messages.isConnected) {
    messages.scrollTop = defilement;
    marquerLaSuite(messages);
    messages.addEventListener("scroll", () => marquerLaSuite(messages), { passive: true });
  }
}

// Messages trop longs pour leur cadre (paysage) : un dégradé en bas montre qu'il reste du
// texte à faire défiler ; il disparaît quand on arrive à la fin.
function marquerLaSuite(boite) {
  boite.classList.toggle("a-suivre", boite.scrollHeight - boite.scrollTop - boite.clientHeight > 1);
}

// Les arrêts montrés : celui de l'écran, ses voisins, et les deux terminus. Le reste de
// la ligne est resserré en "N arrêts".
function arretsVisibles(nombre, ici, maximum) {
  const visibles = new Set([ici]);
  let haut = ici;
  let bas = ici;
  while (visibles.size < maximum && (haut > 0 || bas < nombre - 1)) {
    if (haut > 0) visibles.add((haut -= 1));
    if (visibles.size < maximum && bas < nombre - 1) visibles.add((bas += 1));
  }
  visibles.add(0);
  visibles.add(nombre - 1);
  return visibles;
}

function afficherSchema() {
  const schema = $("tram-schema");
  const ligne = dernierParcours && dernierParcours.lignes[0];
  if (!ligne || ligne.arrets.length < 2) {
    schema.replaceChildren();
    return;
  }
  let maximum = NB_ARRETS_DU_SCHEMA;
  schema.replaceChildren(...elementsDuSchema(ligne, maximum));
  // En paysage, le schéma tient sans défiler : moins d'arrêts s'il déborde encore.
  while (PAYSAGE && maximum > 1 && schema.scrollHeight > schema.clientHeight + 1) {
    maximum -= 1;
    schema.replaceChildren(...elementsDuSchema(ligne, maximum));
  }
}

function elementsDuSchema(ligne, maximum) {
  const maintenant = Date.now();
  const nombre = ligne.arrets.length;
  const ici = ligne.ici >= 0 ? ligne.ici : 0;
  const visibles = arretsVisibles(nombre, ici, maximum);

  const terminusHaut = element("li", "terminus haut");
  terminusHaut.append(icone("i-haut"), element("span", "nom", `Vers ${ligne.arrets[0]}`));
  const elements = [terminusHaut];
  let rang = 0;
  while (rang < nombre) {
    let classe = "arret-ligne";
    if (rang === 0 || rang === nombre - 1) classe += " bout";
    if (rang === ici) classe += " ici";
    const arret = element("li", classe);
    arret.append(element("span", "nom", ligne.arrets[rang]));
    if (rang === ici) arret.append(element("span", "ici-marque", "Ici"));
    // Prochain tram d'un sens encore à son terminus : son heure de départ.
    for (const attente of (ligne.attentes || []).filter((a) => a.rang === rang)) {
      const etiquette = element("span", "depart-terminus");
      etiquette.append(
        icone(rang === 0 ? "i-bas" : "i-haut"),
        document.createTextNode(`Prochain départ : ${formatHeure.format(new Date(attente.heure))}`),
      );
      arret.append(etiquette);
    }
    elements.push(arret);
    if (rang === nombre - 1) break;

    if (visibles.has(rang + 1)) {
      const entre = element("li", "entre");
      for (const tram of ligne.trams.filter((t) => t.entre[0] === rang)) {
        const marque = element("span", "tram-marque");
        marque.append(icone(tram.monte ? "i-haut" : "i-bas"), document.createTextNode(texteMinutes(tram.heure, maintenant)));
        entre.append(marque);
      }
      elements.push(entre);
      rang += 1;
    } else {
      let suivant = rang + 1;
      while (!visibles.has(suivant)) suivant += 1;
      const caches = suivant - rang - 1;
      const ellipse = element("li", "ellipse");
      ellipse.append(element("span", null, caches === 1 ? "1\u00a0arrêt" : `${caches}\u00a0arrêts`));
      elements.push(ellipse);
      rang = suivant;
    }
  }
  const terminusBas = element("li", "terminus bas");
  terminusBas.append(icone("i-bas"), element("span", "nom", `Vers ${ligne.arrets[nombre - 1]}`));
  elements.push(terminusBas);
  return elements;
}

async function chargerSchema() {
  clearTimeout(minuterieSchema); // une seule relecture en attente, même si la vue est rouverte
  if (navigation.page !== "tram") return;
  try {
    const reponse = await fetch("/api/tram", { cache: "no-store" });
    if (reponse.ok) {
      dernierParcours = await reponse.json();
      afficherSchema();
      afficherVueTram(); // les flèches des sens viennent du schéma
    }
  } catch (erreur) {
    // Le schéma garde son dernier état ; nouvel essai dans 30 secondes.
  }
  if (navigation.page === "tram") minuterieSchema = setTimeout(chargerSchema, RELECTURE_SCHEMA_MS);
}

// --- Agenda ----------------------------------------------------------------------------

const RELECTURE_AGENDA_MS = 60 * 1000;
let dernierAgenda = null;
// L'événement qu'on vient d'ajouter (4q) : { id, jour, aMontrer }. Il est marqué "Ajouté" à
// sa place, jusqu'à ce qu'on quitte la vue.
let marqueAjoute = null;

// Une ligne d'événement. Un toucher ouvre son détail dans un panneau. date : le jour de la
// liste ("2027-01-05"), pour marquer l'événement ajouté le jour où il commence.
function ligneEvenement(evenement, heure = evenement.heure, date = null) {
  const neuf = Boolean(marqueAjoute && evenement.id && evenement.id === marqueAjoute.id && date === marqueAjoute.jour);
  let classe = evenement.termine ? "touchable termine" : "touchable";
  if (neuf) classe += " ajoute";
  const ligne = element("li", classe);
  ligne.append(element("span", "ev-heure", heure), element("span", "ev-titre", evenement.titre));
  if (neuf) {
    const marque = element("span", "marque-ajoute");
    marque.append(icone("i-ok"), document.createTextNode("Ajouté"));
    ligne.append(marque);
  }
  ligne.addEventListener("click", () => ouvrirEvenement(evenement));
  return ligne;
}

// Après un ajout, une seule fois : la vue défile jusqu'à l'événement ajouté.
function montrerLaMarque() {
  if (!marqueAjoute || !marqueAjoute.aMontrer) return;
  const ligne = document.querySelector("#page-agenda .evenements li.ajoute");
  if (!ligne) return;
  marqueAjoute.aMontrer = false;
  ligne.scrollIntoView({ block: "nearest" });
}

function ouvrirEvenement(evenement) {
  $("evenement-titre").textContent = insecables(evenement.titre);
  $("evenement-quand").textContent = evenement.quand;
  $("evenement-lieu").textContent = insecables(evenement.lieu);
  $("evenement-lieu-zone").hidden = !evenement.lieu;
  $("evenement-description").textContent = insecables(evenement.description);
  $("evenement-description-zone").hidden = !evenement.description;
  ouvrirPanneau("panneau-evenement");
}

function listeEvenements(evenements, classe, heure = (evenement) => evenement.heure, date = null) {
  const liste = element("ul", classe || "evenements");
  liste.append(...evenements.map((evenement) => ligneEvenement(evenement, heure(evenement), date)));
  return liste;
}

// Sur l'accueil, une heure qui tient sur une ligne, comme sur les maquettes validées
// (D-042) : "08:30 – 09:15" donne "08:30". Sur plusieurs jours : "toute la journée" donne
// "Journée", "jusqu'à 10:00" donne "– 10:00". "Journée" ne change pas. Le texte entier
// reste dans les vues 7 jours et Mois et dans le panneau ; le serveur l'écrit toujours.
function heureAccueil(evenement) {
  const heure = evenement.heure;
  const debut = /^(\d{1,2}:\d{2}) [–-] \d{1,2}:\d{2}$/.exec(heure);
  if (debut) return debut[1];
  if (heure === "toute la journée") return "Journée";
  const fin = /^jusqu['’]à (\d{1,2}:\d{2})$/.exec(heure);
  if (fin) return `–\u00a0${fin[1]}`;
  return heure;
}

// Aujourd'hui, puis le début de demain s'il reste de la place (D-036). En paysage,
// quatre événements du jour au plus (design.md, section 8).
const NB_EVENEMENTS_ACCUEIL = PAYSAGE ? 4 : Infinity;

function afficherAgendaAccueil() {
  const agenda = dernierAgenda;
  const boite = $("agenda-accueil");
  if (!agenda) return;
  const contenu = [];
  if (agenda.evenements.length > 0) {
    const liste = listeEvenements(agenda.evenements.slice(0, NB_EVENEMENTS_ACCUEIL), null, heureAccueil);
    const caches = agenda.evenements.length - liste.children.length;
    if (caches > 0) liste.append(ligneDesAutres(caches));
    contenu.push(liste);
  } else if (agenda.etat === "ok") {
    contenu.push(element("p", "vide", "Rien de prévu aujourd'hui."));
  }
  const demain = agenda.a_venir.find((jour) => jour.jour.startsWith("Demain"));
  if (demain) {
    contenu.push(element("h3", "sous-titre", "Demain"), listeEvenements(demain.evenements, "evenements demain", heureAccueil));
  }
  const message = element("p", "message-donnee");
  messageTechnique(message, agenda.etat, agenda.message);
  contenu.push(message);
  boite.replaceChildren(...contenu);
  if (navigation.page === "accueil") retirerCeQuiDeborde(boite);
}

// "Et 2 autres événements" : ce qui n'est pas montré sur l'accueil.
function ligneDesAutres(caches) {
  const plus = element("li", "plus");
  plus.dataset.caches = String(caches);
  plus.textContent = caches === 1 ? "Et 1\u00a0autre événement" : `Et ${caches}\u00a0autres événements`;
  return plus;
}

// Les événements qui ne tiennent pas sont retirés, jamais coupés à moitié.
function retirerCeQuiDeborde(boite) {
  const deborde = () => boite.scrollHeight > boite.clientHeight + 1;
  if (!deborde()) return;
  const demain = boite.querySelector(".demain");
  if (demain) {
    while (deborde() && demain.children.length > 0) demain.lastElementChild.remove();
    if (demain.children.length === 0) {
      demain.remove();
      boite.querySelector(".sous-titre").remove();
    }
  }
  const liste = boite.querySelector(".evenements");
  if (!liste || !deborde()) return;
  // Une ligne "Et N autres" déjà là (paysage) : on la retire et on garde son compte.
  const deja = liste.querySelector(".plus");
  let caches = deja ? Number(deja.dataset.caches) : 0;
  if (deja) deja.remove();
  while (deborde() && liste.children.length > 1) {
    liste.lastElementChild.remove();
    caches += 1;
  }
  if (caches === 0) return;
  let plus = ligneDesAutres(caches);
  liste.append(plus);
  while (deborde() && liste.children.length > 1) {
    plus.previousElementSibling.remove();
    caches += 1;
    const nouvelle = ligneDesAutres(caches);
    plus.replaceWith(nouvelle);
    plus = nouvelle;
  }
}

// Deux blocs : aujourd'hui et demain, puis les jours suivants. Côte à côte en paysage,
// l'un sous l'autre en portrait.
function afficherSemaine() {
  const agenda = dernierAgenda;
  if (!agenda) return;
  const jours = [{ jour: "Aujourd'hui", date: agenda.aujourdhui, evenements: agenda.evenements }, ...agenda.a_venir];
  const proches = element("div", "jours-proches");
  const suivants = element("div", "jours-suivants");
  jours.forEach((jour, rang) => {
    const bloc = rang === 0 || (rang === 1 && jour.jour.startsWith("Demain")) ? proches : suivants;
    bloc.append(element("h2", "jour-choisi", jour.jour));
    if (jour.evenements.length > 0) bloc.append(listeEvenements(jour.evenements, null, undefined, jour.date));
    else bloc.append(element("p", "vide", "Rien de prévu."));
  });
  if (agenda.a_venir.length === 0 && agenda.etat === "ok") {
    suivants.append(element("p", "vide", "Rien de prévu dans les 7\u00a0prochains jours."));
  }
  const message = element("p", "message-donnee");
  messageTechnique(message, agenda.etat, agenda.message);
  suivants.append(message);
  $("agenda-semaine").replaceChildren(proches, suivants);
  montrerLaMarque();
}

function afficherAgenda(agenda) {
  dernierAgenda = agenda;
  // "Ajouter" seulement si le jeton Google permet d'ajouter (4q). L'ancien jeton, en
  // lecture seule, ne le montre pas.
  $("agenda-ajouter").hidden = agenda.ajout !== true;
  afficherAgendaAccueil();
  if (navigation.page === "agenda") afficherSemaine();
}

// Une lecture. Rend l'attente avant la suivante.
async function lireAgenda() {
  try {
    const reponse = await fetch("/api/agenda", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const agenda = await reponse.json();
    afficherAgenda(agenda);
    return agenda.etat === "attente" ? RELECTURE_DEMARRAGE_MS : RELECTURE_AGENDA_MS;
  } catch (erreur) {
    afficherAgenda({
      ...(dernierAgenda || { evenements: [], a_venir: [] }),
      etat: "injoignable",
      message: SERVEUR_INJOIGNABLE,
    });
    return RELECTURE_APRES_ERREUR_MS;
  }
}

async function chargerAgenda() {
  setTimeout(chargerAgenda, await lireAgenda());
}

// Onglets de la vue Agenda : ils changent le contenu sans ajouter de niveau.
function montrerOnglet(mois) {
  $("onglet-semaine").classList.toggle("actif", !mois);
  $("onglet-mois").classList.toggle("actif", mois);
  $("onglet-semaine").setAttribute("aria-selected", String(!mois));
  $("onglet-mois").setAttribute("aria-selected", String(mois));
  $("agenda-semaine").hidden = mois;
  $("agenda-mois").hidden = !mois;
  $("page-agenda").scrollTop = 0;
}

function choisirOnglet(mois) {
  marqueAjoute = null; // "Ajouté" part quand on change de vue
  montrerOnglet(mois);
  if (mois) ouvrirMoisCourant();
  else afficherSemaine();
}

$("voir-semaine").addEventListener("click", () => {
  ouvrirPage("agenda");
  choisirOnglet(false);
});
$("onglet-semaine").addEventListener("click", () => choisirOnglet(false));
$("onglet-mois").addEventListener("click", () => choisirOnglet(true));

// --- Agenda, onglet "Mois" : tout l'agenda, passé et avenir, un mois à la fois --------

const JOURS_COURTS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

let moisAffiche = null; // { annee, mois } avec mois de 1 à 12
let jourChoisi = null; // "2027-04-04"
let dernierMois = null;
let numeroDeDemande = 0;

function aujourdhuiAOslo() {
  // Date du jour à Oslo, quel que soit le réglage de la machine.
  const [annee, mois, jour] = new Intl.DateTimeFormat("sv-SE", { timeZone: FUSEAU })
    .format(new Date())
    .split("-")
    .map(Number);
  return { annee, mois, jour };
}

function cleDuMois({ annee, mois }) {
  return `${String(annee).padStart(4, "0")}-${String(mois).padStart(2, "0")}`;
}

function decalerMois(ecart) {
  let mois = moisAffiche.mois + ecart;
  let annee = moisAffiche.annee;
  while (mois < 1) { mois += 12; annee -= 1; }
  while (mois > 12) { mois -= 12; annee += 1; }
  chargerMois({ annee, mois }, null);
}

function afficherJourChoisi() {
  const donnees = dernierMois;
  const jour = donnees && donnees.jours.find((j) => j.date === jourChoisi);
  for (const case_ of $("mois-grille").querySelectorAll("button")) {
    case_.classList.toggle("choisi", case_.dataset.date === jourChoisi);
  }
  if (!jour) {
    $("mois-jour-titre").textContent = "";
    $("mois-jour-evenements").replaceChildren();
    return;
  }
  $("mois-jour-titre").textContent = jour.titre;
  $("mois-jour-evenements").replaceChildren(
    ...(jour.evenements.length > 0
      ? jour.evenements.map((evenement) => ligneEvenement(evenement, undefined, jour.date))
      : [element("li", "vide", "Rien de prévu ce jour-là.")]),
  );
  montrerLaMarque();
}

// Les cases d'une grille de mois : les noms des jours, les cases vides avant le 1er
// (semaine du lundi), puis une case par jour, faite par faireCase(date, numero). Pour la vue
// "Mois" et pour "Autre date" dans l'ajout d'un événement (4q).
function casesDuMois(annee, mois, faireCase) {
  const cases = JOURS_COURTS.map((nom) => element("li", "nom-jour", nom));
  const decalage = (new Date(Date.UTC(annee, mois - 1, 1)).getUTCDay() + 6) % 7;
  for (let i = 0; i < decalage; i += 1) cases.push(element("li", "vide-case"));
  const nombre = new Date(Date.UTC(annee, mois, 0)).getUTCDate();
  for (let numero = 1; numero <= nombre; numero += 1) {
    const li = element("li");
    li.append(faireCase(`${cleDuMois({ annee, mois })}-${String(numero).padStart(2, "0")}`, numero));
    cases.push(li);
  }
  return cases;
}

function afficherMois(donnees) {
  dernierMois = donnees;
  $("mois-titre").textContent = majuscule(donnees.titre);
  messageTechnique($("mois-etat"), donnees.etat, donnees.message);
  const parDate = new Map(donnees.jours.map((jour) => [jour.date, jour]));
  const [annee, numeroDuMois] = donnees.mois.split("-").map(Number);
  const cases = casesDuMois(annee, numeroDuMois, (date, numero) => {
    const jour = parDate.get(date) || { evenements: [], aujourdhui: false };
    const case_ = bouton(jour.aujourdhui ? "aujourdhui" : "", String(numero), () => {
      jourChoisi = date;
      afficherJourChoisi();
    });
    case_.dataset.date = date;
    // Un point par événement, trois au plus.
    for (let i = 0; i < Math.min(3, jour.evenements.length); i += 1) case_.append(element("i"));
    return case_;
  });
  $("mois-grille").replaceChildren(...cases);
  const ici = aujourdhuiAOslo();
  $("mois-aujourdhui").hidden = cleDuMois(moisAffiche) === cleDuMois(ici);
  afficherJourChoisi();
}

async function chargerMois(mois, jour) {
  moisAffiche = mois;
  jourChoisi = jour;
  const demande = (numeroDeDemande += 1);
  $("mois-titre").textContent = cleDuMois(mois);
  try {
    const reponse = await fetch(`/api/agenda/mois?mois=${cleDuMois(mois)}`, { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const donnees = await reponse.json();
    if (demande !== numeroDeDemande) return; // un autre mois a été demandé entre-temps
    afficherMois(donnees);
  } catch (erreur) {
    if (demande !== numeroDeDemande) return;
    messageTechnique($("mois-etat"), "injoignable", SERVEUR_INJOIGNABLE);
  }
}

function ouvrirMoisCourant() {
  const { annee, mois, jour } = aujourdhuiAOslo();
  chargerMois({ annee, mois }, `${cleDuMois({ annee, mois })}-${String(jour).padStart(2, "0")}`);
}

$("mois-precedent").addEventListener("click", () => decalerMois(-1));
$("mois-suivant").addEventListener("click", () => decalerMois(1));
$("mois-aujourdhui").addEventListener("click", ouvrirMoisCourant);

// --- Agenda : ajouter un événement (4q, D-053) -----------------------------------------

// Maquette validée le 01/01/2027 : design/maquettes/agenda-ajout.html et
// design.md, "Ajouter un événement dans l'agenda". Une sous-vue de l'Agenda, avec trois
// blocs : "Quand", "Titre" et "Lieu" (facultatif). Rien n'est choisi d'avance, sauf la durée
// (une heure). Le serveur vérifie tout et construit seul la demande à Google. La page garde
// le même identifiant d'envoi jusqu'à la réussite : un nouvel essai, ou un second toucher,
// ne crée pas de double. La saisie commencée reste jusqu'à minuit, même si on quitte la vue
// ou si l'écran s'éteint.

const NB = "\u00a0";
const JOURS_SEMAINE = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];
const NOMS_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
const NOMS_MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
const DUREE_DEPART_MIN = 60;
const DUREE_MAXIMUM_MIN = 1435; // 23 h 55
const ATTENTE_AJOUT_MS = 45 * 1000; // au-delà : "Google ne répond pas"
const RANGEES_HEURES = [["Matin", 6], ["Après-midi", 12], ["Soir", 18], ["Nuit", 0]];
const NOMS_TEXTE = { titre: ["Titre", "Écris le titre"], lieu: ["Lieu", "Écris le lieu, ou laisse vide"] };
const MESSAGES_ENVOI = {
  panne: `Google ne répond pas. Rien${NB}n'est perdu.`,
  refus: `Google refuse l'ajout. À${NB}faire sur le${NB}téléphone.`,
};
const CHIFFRES_BASE32 = "0123456789abcdefghijklmnopqrstuv"; // les caractères permis par Google

// La saisie. jour : une date ("2027-01-05"), jamais "demain". debut : minutes depuis minuit ;
// duree : minutes. envoi : null, "attente", "panne", "refus" ou "saisie" (refusée par Tavla).
// id : l'identifiant d'envoi, gardé jusqu'à la réussite ; envoye : déjà envoyé une fois.
function nouvelleSaisie() {
  return {
    jour: null, debut: null, duree: DUREE_DEPART_MIN, finChoisie: false, journee: false, borne: "debut",
    titre: "", lieu: "", commenceA: null, jourDeSaisie: null, id: null, envoye: false, envoi: null, messageEnvoi: "",
  };
}

let saisie = nouvelleSaisie();
// La sous-vue : partie remplie ("quand", "titre" ou "lieu"), mois de "Autre date" ("2027-02")
// ou null, saisie reprise, vue d'où l'on vient ("semaine" ou "mois").
const ajout = { ouvert: false, partie: "quand", grille: null, grilleDessinee: "", reprise: false, origine: "semaine", minute: "" };
let clavierAjout = null;

// ---- Les dates, à Oslo. Un jour est un texte "2027-01-05".

const dateMidi = (jour) => new Date(`${jour}T12:00:00Z`);
const deuxChiffres = (n) => String(n).padStart(2, "0");

function plusJours(jour, n) {
  const date = dateMidi(jour);
  date.setUTCDate(date.getUTCDate() + n);
  return date.toISOString().slice(0, 10);
}

function aujourdhuiIso() {
  const { annee, mois, jour } = aujourdhuiAOslo();
  return `${cleDuMois({ annee, mois })}-${deuxChiffres(jour)}`;
}

function minutesAOslo() {
  const [heures, minutes] = formatHeure.format(new Date()).split(":").map(Number);
  return heures * 60 + minutes;
}

const ecartJours = (jour) => Math.round((dateMidi(jour) - dateMidi(aujourdhuiIso())) / 86400000);
const nomSemaine = (jour) => JOURS_SEMAINE[dateMidi(jour).getUTCDay()];
const numeroDuJour = (jour) => dateMidi(jour).getUTCDate();
const heureEnTexte = (minutes) => `${deuxChiffres(Math.floor((minutes % 1440) / 60))}:${deuxChiffres(minutes % 60)}`;

// "mardi 5 janvier", avec l'année si ce n'est pas celle d'aujourd'hui.
function nomDuJour(jour) {
  const annee = jour.slice(0, 4) === aujourdhuiIso().slice(0, 4) ? "" : ` ${jour.slice(0, 4)}`;
  return `${nomSemaine(jour)} ${numeroDuJour(jour)}${NB}${NOMS_MOIS[dateMidi(jour).getUTCMonth()]}${annee}`;
}

// ---- Ce qu'on va ajouter, en toutes lettres

const finSaisie = () => saisie.debut + saisie.duree;
const titrePret = () => saisie.titre.trim() !== "";
const lieuPret = () => saisie.lieu.trim() !== ""; // facultatif : ne bloque jamais "Ajouter"

function ceQuiManque() {
  return [!saisie.jour && "le jour", !saisie.journee && saisie.debut === null && "l'heure", !titrePret() && "le titre"].filter(Boolean);
}

function heuresEnMots() {
  if (saisie.journee) return "toute la journée";
  if (saisie.debut === null) return null;
  return `de ${heureEnTexte(saisie.debut)} à${NB}${heureEnTexte(finSaisie())}` + (finSaisie() > 1440 ? `, le${NB}lendemain` : "");
}

// La distance du jour rend visible une erreur de semaine ou de mois. Un moment passé se
// voit, mais ne bloque pas.
function noteDuJour() {
  if (!saisie.jour) return [];
  const n = ecartJours(saisie.jour);
  const maintenant = minutesAOslo();
  const commence = !saisie.journee && saisie.debut !== null && n * 1440 + saisie.debut < maintenant;
  const fini = saisie.journee || saisie.debut === null ? n < 0 : n * 1440 + finSaisie() <= maintenant;
  const loin = n === 0 ? "aujourd'hui" : n === 1 ? "demain" : n === -1 ? "hier"
    : n < 0 ? `il y a ${-n}${NB}jours` : n < 60 ? `dans ${n}${NB}jours` : `dans ${Math.round(n / 30.4)}${NB}mois`;
  const note = (texte, attention) => {
    const ligne = element("span", attention ? "recap-note attention" : "recap-note");
    if (attention) ligne.append(icone("i-alerte"));
    ligne.append(element("span", null, texte));
    return [ligne];
  };
  if (fini) return note(`${majuscule(loin)}, déjà${NB}passé`, true);
  if (commence) return note(`${majuscule(loin)}, déjà${NB}commencé`, true);
  // "Samedi à 2 h" se comprend de deux façons : on dit de quelle nuit il s'agit.
  const nuit = !saisie.journee && saisie.debut !== null && saisie.debut < 360
    ? `, dans la nuit de ${nomSemaine(plusJours(saisie.jour, -1))} à${NB}${nomSemaine(saisie.jour)}` : "";
  return note(`${loin}${nuit}`, false);
}

function valeurRecap(texte, aChoisir, long = false) {
  const classe = aChoisir ? "recap-valeur a-choisir" : long ? "recap-valeur long" : "recap-valeur";
  return element("span", classe, texte);
}

function afficherRecap() {
  const jour = saisie.jour ? majuscule(nomDuJour(saisie.jour)) : null;
  const heures = heuresEnMots();
  const quand = $("ajout-bloc-quand");
  quand.classList.toggle("ouvert", ajout.partie === "quand");
  const lignes = !jour && !heures ? [valeurRecap("Choisis un jour et une heure", true)]
    : [valeurRecap(jour || "Choisis un jour", !jour), valeurRecap(heures || "Choisis une heure", !heures)];
  quand.replaceChildren(element("span", "recap-nom", "Quand"), ...lignes, ...noteDuJour());

  const titre = $("ajout-bloc-titre");
  titre.classList.toggle("ouvert", ajout.partie === "titre");
  const texteTitre = element("span", "recap-texte");
  texteTitre.append(
    element("span", "recap-nom", "Titre"),
    titrePret() ? valeurRecap(saisie.titre, false, saisie.titre.length > 36)
      : valeurRecap(ajout.partie === "titre" ? "À écrire" : "Touche ici pour l'écrire", true),
  );
  titre.replaceChildren(texteTitre);

  const lieu = $("ajout-bloc-lieu");
  lieu.classList.toggle("ouvert", ajout.partie === "lieu");
  lieu.classList.toggle("vide", !lieuPret());
  const texteLieu = element("span", "recap-texte");
  texteLieu.append(
    element("span", "recap-nom", "Lieu"),
    lieuPret() ? valeurRecap(saisie.lieu, false, saisie.lieu.length > 36) : element("span", "recap-facultatif", "facultatif"),
  );
  lieu.replaceChildren(texteLieu);

  const manque = ceQuiManque();
  const phrase = manque.length ? `Il manque ${manque.length > 1 ? `${manque.slice(0, -1).join(", ")} et ${manque.at(-1)}` : manque[0]}.` : "";
  const echec = saisie.envoi === "saisie" ? saisie.messageEnvoi : MESSAGES_ENVOI[saisie.envoi];
  const message = $("ajout-message");
  if (echec) {
    const ligne = element("p", "echec");
    ligne.append(icone("i-alerte"), element("span", null, echec));
    message.replaceChildren(ligne);
  } else {
    const reprise = ajout.reprise && saisie.commenceA ? [element("p", null, `Saisie commencée à ${saisie.commenceA}.`), document.createTextNode(" ")] : [];
    message.replaceChildren(...reprise, element("p", null, phrase));
  }

  const envoyer = $("ajout-envoyer");
  const attente = saisie.envoi === "attente";
  if (attente) envoyer.replaceChildren(document.createTextNode("Ajout en cours…"));
  else if (saisie.envoi === "panne" || saisie.envoi === "refus") envoyer.replaceChildren(document.createTextNode("Réessayer"));
  else envoyer.replaceChildren(icone("i-plus"), document.createTextNode("Ajouter"));
  envoyer.disabled = manque.length > 0 || attente;
}

// Quand tout est long en même temps, le texte des blocs rapetisse d'un cran ou de deux : le
// premier cran où tout se lit, mesuré sur la page (voir .recap[data-cran] dans le CSS).
function ajusterRecap() {
  const vue = $("ajout");
  const recap = $("ajout-recap");
  if (!ajout.ouvert || vue.hidden) return;
  for (const cran of [0, 1, 2, 3]) {
    recap.dataset.cran = String(cran);
    if (recap.scrollHeight <= recap.clientHeight + 1 && vue.scrollHeight <= vue.clientHeight + 1) return;
  }
}

// ---- Partie "Quand" : le jour, le début ou la fin, l'heure, les minutes

function afficherBande() {
  const aujourdhui = aujourdhuiIso();
  const jours = Array.from({ length: 7 }, (_, i) => plusJours(aujourdhui, i));
  const loin = Boolean(saisie.jour) && !jours.includes(saisie.jour);
  const cases = $("ajout-jours").querySelectorAll("button");
  jours.forEach((jour, i) => {
    const nom = i === 0 ? "Aujourd'hui" : i === 1 ? "Demain" : majuscule(nomSemaine(jour).slice(0, 3));
    cases[i].dataset.jour = jour;
    cases[i].replaceChildren(document.createTextNode(nom), element("b", null, String(numeroDuJour(jour))));
    cases[i].classList.toggle("choisi", jour === saisie.jour);
  });
  // La huitième case : "Autre date", ou la date choisie ailleurs ("Jeu 14 janv.").
  const autre = cases[7];
  if (loin) {
    autre.replaceChildren(
      document.createTextNode(majuscule(nomSemaine(saisie.jour).slice(0, 3))),
      element("b", null, `${numeroDuJour(saisie.jour)}${NB}${NOMS_MOIS_COURTS[dateMidi(saisie.jour).getUTCMonth()]}`),
    );
  } else {
    autre.replaceChildren(document.createTextNode("Autre"), element("b", null, "date"));
  }
  autre.classList.toggle("choisi", loin && !ajout.grille);
  autre.classList.toggle("regle", Boolean(ajout.grille));
}

function afficherHeures() {
  const [debut, fin, journee] = $("ajout-bornes").children;
  debut.replaceChildren(document.createTextNode("Début "), ...(saisie.debut === null ? [] : [element("b", null, heureEnTexte(saisie.debut))]));
  debut.classList.toggle("regle", saisie.borne === "debut" && !saisie.journee);
  fin.replaceChildren(document.createTextNode("Fin "), ...(saisie.debut === null ? [] : [element("b", null, heureEnTexte(finSaisie()))]));
  fin.classList.toggle("regle", saisie.borne === "fin");
  fin.disabled = saisie.debut === null;
  journee.classList.toggle("choisi", saisie.journee);

  const rang = saisie.borne === "fin" ? finSaisie() : saisie.debut; // l'heure qu'on règle
  const choisie = saisie.debut === null ? null : Math.floor((rang % 1440) / 60);
  const passeeAvant = saisie.jour === aujourdhuiIso() ? minutesAOslo() : -1;
  for (const touche of $("ajout-heures-touches").querySelectorAll("button")) {
    const x = Number(touche.dataset.heure);
    const dedans = saisie.debut !== null && [x * 60, x * 60 + 1440].some((t) => t + 59 >= saisie.debut && t < finSaisie());
    const passe = saisie.borne === "debut" && x * 60 + 59 < passeeAvant;
    // La fin dans la même heure qu'un début à :45 ou plus : l'heure suivante, pas celle-ci.
    const impossible = saisie.borne === "fin" && x !== choisie && x === Math.floor(saisie.debut / 60) && saisie.debut % 60 >= 45;
    touche.classList.toggle("choisi", x === choisie);
    touche.classList.toggle("dedans", x !== choisie && dedans);
    touche.classList.toggle("passe", passe);
    touche.disabled = impossible;
  }
  $("ajout-lendemain").hidden = !(saisie.borne === "fin" && saisie.debut !== null && saisie.debut >= 360);

  const minute = choisie === null ? null : rang % 60;
  const tropTot = (q) => saisie.borne === "fin" && Math.floor(finSaisie() / 60) * 60 + q <= saisie.debut;
  for (const touche of $("ajout-minutes").querySelectorAll("button")) {
    if (touche.dataset.minute !== undefined) {
      const q = Number(touche.dataset.minute);
      touche.classList.toggle("choisi", minute === q);
      touche.disabled = choisie === null || tropTot(q);
    } else {
      touche.disabled = choisie === null || (saisie.borne === "fin" && saisie.duree + Number(touche.dataset.pas) <= 0);
    }
  }
}

// "Autre date" : la grille du mois, celle de la vue "Mois", sans les points ; le passé est pâle.
// Refaite seulement quand le mois, le jour choisi ou aujourd'hui change.
function afficherGrilleAjout() {
  const aujourdhui = aujourdhuiIso();
  const cle = `${ajout.grille}|${saisie.jour}|${aujourdhui}`;
  if (cle === ajout.grilleDessinee) return;
  ajout.grilleDessinee = cle;
  const [annee, mois] = ajout.grille.split("-").map(Number);
  $("ajout-mois-titre").textContent = `${majuscule(NOMS_MOIS[mois - 1])} ${annee}`;
  $("ajout-grille").replaceChildren(...casesDuMois(annee, mois, (date, numero) => {
    const classes = [date === aujourdhui && "aujourdhui", date === saisie.jour && "choisi", date < aujourdhui && "passe"];
    const case_ = bouton(classes.filter(Boolean).join(" "), String(numero), () => agir(() => {
      saisie.jour = date;
      ajout.grille = null;
    }, true));
    case_.dataset.date = date;
    return case_;
  }));
}

function afficherQuand() {
  afficherBande();
  const grille = Boolean(ajout.grille);
  $("ajout-heures").hidden = grille;
  $("ajout-autre-date").hidden = !grille;
  if (grille) afficherGrilleAjout();
  else {
    ajout.grilleDessinee = "";
    afficherHeures();
  }
}

// ---- Parties "Titre" et "Lieu" : le même champ et le même clavier

function afficherTexte() {
  const [nom, consigne] = NOMS_TEXTE[ajout.partie];
  const texte = saisie[ajout.partie];
  const champ = $("ajout-champ");
  $("ajout-champ-nom").textContent = nom;
  champ.placeholder = consigne;
  champ.value = texte;
  montrerLaFin(champ);
  $("ajout-texte-message").textContent = texte.length >= LONGUEUR_TEXTE ? `${LONGUEUR_TEXTE} lettres au plus.` : "";
}

function afficherAjout() {
  if (!ajout.ouvert) return;
  const quand = ajout.partie === "quand";
  $("ajout-partie").classList.toggle("quand", quand);
  $("ajout-partie").classList.toggle("texte", !quand);
  $("ajout-quand").hidden = !quand;
  $("ajout-texte").hidden = quand;
  $("ajout-vider").hidden = !ajout.reprise;
  if (quand) afficherQuand();
  else afficherTexte();
  afficherRecap();
  ajusterRecap();
  ajout.minute = `${aujourdhuiIso()} ${minutesAOslo()}`;
}

// Chaque minute, et à minuit : "déjà passé", "demain" et la bande des jours se recalculent.
// Une saisie ouverte à minuit n'est pas effacée.
function suivreLHeureDansLAjout() {
  if (ajout.ouvert && ajout.minute !== `${aujourdhuiIso()} ${minutesAOslo()}`) afficherAjout();
}

// ---- Ce que fait chaque toucher

function noterLaSaisie() {
  if (!saisie.commenceA) saisie.commenceA = formatHeure.format(new Date());
  saisie.jourDeSaisie = aujourdhuiIso(); // gardée jusqu'au minuit qui suit
}

// Pendant l'envoi, un toucher ne fait rien. Après un échec, le premier toucher retire le
// message : tout se corrige.
function agir(action, modifie = false) {
  if (saisie.envoi === "attente") return;
  if (saisie.envoi) {
    saisie.envoi = null;
    saisie.messageEnvoi = "";
  }
  action();
  if (modifie) noterLaSaisie();
  afficherAjout();
}

function toucherHeure(x) {
  const hh = x * 60;
  if (saisie.borne === "debut") {
    saisie.debut = hh + (saisie.debut === null ? 0 : saisie.debut % 60); // changer le début garde la durée
    saisie.journee = false;
    return;
  }
  let fin = hh + (saisie.finChoisie ? finSaisie() % 60 : 0); // la première heure de fin touchée : une heure pile
  saisie.finChoisie = true;
  if (hh === Math.floor(saisie.debut / 60) * 60 && fin <= saisie.debut) fin = hh + (Math.floor((saisie.debut % 60) / 15) + 1) * 15; // même heure : le quart suivant
  if (fin <= saisie.debut) fin += 1440; // plus tôt que le début : le lendemain
  saisie.duree = fin - saisie.debut;
}

function toucherMinute(q) {
  saisie.finChoisie ||= saisie.borne === "fin";
  if (saisie.borne === "debut") saisie.debut = Math.floor(saisie.debut / 60) * 60 + q;
  else saisie.duree = Math.floor(finSaisie() / 60) * 60 + q - saisie.debut;
}

function toucherPas(n) {
  saisie.finChoisie ||= saisie.borne === "fin";
  if (saisie.borne === "debut") saisie.debut = (saisie.debut + n + 1440) % 1440;
  else saisie.duree = Math.min(DUREE_MAXIMUM_MIN, saisie.duree + n);
}

function choisirPartie(partie) {
  ajout.partie = partie;
  ajout.grille = null;
  // Dans un champ vide, "Maj" est déjà active : la première lettre est une majuscule.
  if (partie !== "quand") clavierAjout.mettreMaj(!saisie[partie]);
}

function changerMoisAutreDate(ecart) {
  const [annee, mois] = ajout.grille.split("-").map(Number);
  const date = new Date(Date.UTC(annee, mois - 1 + ecart, 1));
  ajout.grille = date.toISOString().slice(0, 7);
}

// ---- Ouvrir, quitter, tout effacer

function montrerLaSousVue(ouverte) {
  ajout.ouvert = ouverte;
  $("ajout").hidden = !ouverte;
  $("agenda-haut").hidden = ouverte;
  $("agenda-onglets").hidden = ouverte;
  if (ouverte) {
    $("agenda-semaine").hidden = true;
    $("agenda-mois").hidden = true;
    $("page-agenda").scrollTop = 0;
  }
}

function ouvrirAjout() {
  // La saisie est gardée jusqu'à minuit, pas plus.
  if (saisie.envoi !== "attente" && saisie.jourDeSaisie && saisie.jourDeSaisie !== aujourdhuiIso()) saisie = nouvelleSaisie();
  marqueAjoute = null;
  ajout.origine = $("agenda-mois").hidden ? "semaine" : "mois";
  if (saisie.commenceA) {
    // Une saisie commencée : on la retrouve, avec "Saisie commencée à ..." et "Tout effacer".
    ajout.reprise = true;
    if (saisie.envoi !== "attente") {
      saisie.envoi = null;
      saisie.messageEnvoi = "";
    }
  } else {
    saisie = nouvelleSaisie();
    ajout.partie = "quand";
    ajout.grille = null;
    ajout.reprise = false;
    // Depuis "Mois", le jour touché dans la grille est déjà choisi.
    if (ajout.origine === "mois" && jourChoisi) saisie.jour = jourChoisi;
  }
  montrerLaSousVue(true);
  afficherAjout();
}

function fermerAjout() {
  montrerLaSousVue(false);
  ajout.grille = null;
  montrerOnglet(ajout.origine === "mois");
  if (ajout.origine === "mois") afficherJourChoisi();
  else afficherSemaine();
}

// Quitter l'Agenda (Accueil, Courses, retour seul à l'accueil, écran éteint) : la sous-vue
// se ferme, la saisie reste, la marque "Ajouté" part.
function quitterLaVueAgenda() {
  marqueAjoute = null;
  if (ajout.ouvert) fermerAjout();
}

function viderSaisie() {
  saisie = nouvelleSaisie();
  ajout.partie = "quand";
  ajout.grille = null;
  ajout.reprise = false;
}

// ---- L'envoi

function nouvelIdentifiant() {
  const octets = crypto.getRandomValues(new Uint8Array(32));
  return Array.from(octets, (octet) => CHIFFRES_BASE32[octet % 32]).join("");
}

async function envoyerAjout() {
  if (saisie.envoi === "attente" || ceQuiManque().length > 0) return;
  const envoi = saisie;
  if (!envoi.id) envoi.id = nouvelIdentifiant();
  const demande = { id: envoi.id, titre: envoi.titre.trim(), lieu: envoi.lieu.trim(), jour: envoi.jour, reprise: envoi.envoye };
  if (envoi.journee) demande.journee = true;
  else Object.assign(demande, { debut: envoi.debut, duree: envoi.duree });
  // Un nouvel essai, même avec une saisie corrigée, garde l'identifiant : le serveur
  // vérifie d'abord si le premier envoi est arrivé chez Google.
  envoi.envoye = true;
  envoi.envoi = "attente";
  envoi.messageEnvoi = "";
  afficherAjout();
  let resultat;
  const controle = new AbortController();
  const minuterie = setTimeout(() => controle.abort(), ATTENTE_AJOUT_MS);
  try {
    const reponse = await fetch("/api/agenda/ajouter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(demande),
      signal: controle.signal,
    });
    resultat = await reponse.json();
  } catch (erreur) {
    resultat = { ok: false, erreur: "panne" }; // serveur ou Google injoignable : rien n'est perdu
  } finally {
    clearTimeout(minuterie);
  }
  if (saisie !== envoi) return;
  if (resultat.ok) {
    await reussiteAjout(resultat);
    return;
  }
  envoi.envoi = ["refus", "saisie"].includes(resultat.erreur) ? resultat.erreur : "panne";
  envoi.messageEnvoi = resultat.message || "";
  afficherAjout();
}

// La réussite : on revient à l'Agenda, et l'événement est à sa place, marqué "Ajouté". Parti
// de "7 jours", on y revient si la date y est ; sinon "Mois" s'ouvre au bon jour. Parti de
// "Mois", on revient à "Mois".
async function reussiteAjout(resultat) {
  await lireAgenda(); // le serveur a déjà l'événement dans ses 7 jours
  const montrer = ajout.ouvert && navigation.page === "agenda";
  viderSaisie();
  if (!montrer) return; // on a quitté la vue pendant l'envoi : la saisie est ajoutée, rien à montrer
  marqueAjoute = { id: resultat.id, jour: resultat.jour, aMontrer: true };
  const ecart = ecartJours(resultat.jour);
  const versLeMois = ajout.origine === "mois" || ecart < 0 || ecart > 7;
  montrerLaSousVue(false);
  montrerOnglet(versLeMois);
  if (versLeMois) {
    const [annee, mois] = resultat.jour.split("-").map(Number);
    chargerMois({ annee, mois }, resultat.jour);
  } else {
    afficherSemaine();
  }
}

// ---- Les touches, construites une fois

function construireAjout() {
  const bande = $("ajout-jours");
  for (let i = 0; i < 8; i += 1) {
    const case_ = bouton(null, null, i < 7
      ? () => agir(() => {
        saisie.jour = case_.dataset.jour;
        ajout.grille = null;
      }, true)
      : () => agir(() => {
        ajout.grille = ajout.grille ? null : (saisie.jour || aujourdhuiIso()).slice(0, 7);
      }));
    const li = element("li");
    li.append(case_);
    bande.append(li);
  }

  $("ajout-bornes").append(
    bouton(null, null, () => agir(() => {
      saisie.borne = "debut";
      saisie.journee = false;
    })),
    bouton(null, null, () => agir(() => {
      saisie.borne = "fin";
      saisie.journee = false;
    })),
    bouton(null, "Toute la journée", () => agir(() => {
      saisie.journee = !saisie.journee; // une heure touchée ensuite l'annule
      saisie.debut = null;
      saisie.duree = DUREE_DEPART_MIN;
      saisie.finChoisie = false;
      saisie.borne = "debut";
    }, true)),
  );

  // Quatre rangées de six heures, avec les mots de la vue Météo. La nuit est en dernier :
  // une fin après minuit se lit à la suite de la soirée.
  const heures = $("ajout-heures-touches");
  for (const [nom, premiere] of RANGEES_HEURES) {
    const titre = element("span", null, nom);
    if (premiere === 0) {
      const lendemain = element("small", null, "le lendemain");
      lendemain.id = "ajout-lendemain";
      lendemain.hidden = true;
      titre.append(lendemain);
    }
    heures.append(titre);
    for (let x = premiere; x < premiere + 6; x += 1) {
      const touche = bouton(null, String(x), () => agir(() => toucherHeure(x), true));
      touche.dataset.heure = String(x);
      heures.append(touche);
    }
  }

  const minutes = $("ajout-minutes");
  minutes.append(element("span", null, "Minutes"));
  for (const q of [0, 15, 30, 45]) {
    const touche = bouton(null, `:${deuxChiffres(q)}`, () => agir(() => toucherMinute(q), true));
    touche.dataset.minute = String(q);
    minutes.append(touche);
  }
  for (const [n, signe] of [[-5, "−"], [5, "+"]]) {
    const touche = bouton("pas", `${signe}${NB}5${NB}min`, () => agir(() => toucherPas(n), true));
    touche.dataset.pas = String(n);
    minutes.append(touche);
  }

  $("ajout-mois-precedent").addEventListener("click", () => agir(() => changerMoisAutreDate(-1)));
  $("ajout-mois-suivant").addEventListener("click", () => agir(() => changerMoisAutreDate(1)));

  clavierAjout = construireClavier($("ajout-clavier"), {
    lire: () => saisie[ajout.partie] || "",
    ecrire: (texte) => agir(() => {
      saisie[ajout.partie] = texte;
    }, true),
    bloque: () => saisie.envoi === "attente",
  }, true);
  clavierAjout.mettreMaj(true);

  $("ajout-bloc-quand").addEventListener("click", () => agir(() => choisirPartie("quand")));
  $("ajout-bloc-titre").addEventListener("click", () => agir(() => choisirPartie("titre")));
  $("ajout-bloc-lieu").addEventListener("click", () => agir(() => choisirPartie("lieu")));
  $("ajout-envoyer").addEventListener("click", () => {
    if (saisie.envoi === "attente") return;
    envoyerAjout();
  });
  $("ajout-quitter").addEventListener("click", () => {
    if (saisie.envoi !== "attente") fermerAjout();
  });
  $("ajout-vider").addEventListener("click", () => agir(viderSaisie));
  $("agenda-ajouter").addEventListener("click", ouvrirAjout);
}

// --- Repas : zone "Ce soir" et vue Repas (bande des 7 jours et fiche) -------------------

const RELECTURE_REPAS_MS = 5 * 60 * 1000;
let dernierRepas = null;
let platChoisi = null; // rang dans la semaine
let numeroDeFiche = 0;

function dateDuPlat(plat) {
  return plat.date ? new Date(`${plat.date}T12:00:00Z`) : null;
}

function afficherSoir() {
  const repas = dernierRepas;
  const zone = $("zone-soir");
  const texte = element("div", "soir-texte");
  texte.append(element("h2", null, "Ce soir"));
  const contenu = [texte];
  if (repas.ce_soir) {
    texte.append(element("div", "plat", repas.ce_soir.titre));
    // Le temps : à droite en portrait, sous le plat en paysage.
    if (repas.ce_soir.temps) {
      const temps = element("span", "plat-temps", repas.ce_soir.temps);
      if (PAYSAGE) texte.append(temps);
      else contenu.push(temps);
    }
  } else if (repas.semaine.length > 0) {
    texte.append(element("div", "plat discret", "Pas de plat prévu"));
  }
  const message = element("p", "message-donnee");
  messageTechnique(message, repas.etat, repas.message);
  texte.append(message);
  if (repas.semaine.length > 0) contenu.push(icone("i-suite", "fleche"));
  zone.replaceChildren(...contenu);
  ajusterPlat();
}

// En paysage, le plat du soir s'écrit en 68 px sur deux lignes au plus ; plus long, en
// 56 px sur trois lignes au plus (design.md, section 8).
function ajusterPlat() {
  const plat = document.querySelector("#zone-soir .plat");
  if (!PAYSAGE || !plat || navigation.page !== "accueil") return;
  plat.classList.remove("long");
  if (plat.offsetHeight > parseFloat(getComputedStyle(plat).lineHeight) * 2 + 2) plat.classList.add("long");
}

function afficherBandeDesJours() {
  const repas = dernierRepas;
  $("repas-jours").replaceChildren(
    ...repas.semaine.map((plat, rang) => {
      let classe = rang === platChoisi ? "choisi" : "";
      if (plat.passe) classe += " passe";
      const date = dateDuPlat(plat);
      const case_ = bouton(classe.trim(), null, () => choisirPlat(rang));
      if (date) {
        const nom = majuscule(formatJourCourt.format(date).replace(".", ""));
        case_.append(document.createTextNode(nom), element("b", null, formatNumeroDuJour.format(date)));
      } else {
        case_.append(element("b", null, plat.jour));
      }
      const li = element("li");
      li.append(case_);
      return li;
    }),
  );
}

// Un texte arrive en morceaux : {texte, gras, italique}. Rien n'est lu comme du HTML.
// Espaces insécables (D-042) : aussi quand le nombre et l'unité sont dans deux morceaux
// ("**190** °C").
function texteRiche(morceaux, balise = "span", classe) {
  const noeud = element(balise, classe);
  const textes = morceaux.map((morceau) => insecables(morceau.texte));
  for (let i = 1; i < textes.length; i += 1) {
    if (/\d$/.test(textes[i - 1])) textes[i] = insecables(`0${textes[i]}`).slice(1);
  }
  morceaux.forEach((morceau, i) => {
    let cible = document.createTextNode(textes[i]);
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
  });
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

// Titre de partie sans son pictogramme : "⚠️ À savoir" donne "À savoir".
function sansPictogramme(texte) {
  return (texte || "").replace(/^[^\p{L}\p{N}(]+/u, "").trim();
}

// Le petit résumé du haut de la fiche, sans ses émojis.
function sansEmojis(morceaux) {
  return morceaux
    .map((morceau) => ({ ...morceau, texte: morceau.texte.replace(/[\p{Extended_Pictographic}\uFE0F\u200D]/gu, "") }))
    .filter((morceau) => morceau.texte.trim() !== "");
}

// Le résumé des fiches commence par le temps ("46 min · Truite · … · N personnes"), déjà
// écrit dans l'en-tête : on retire ce premier morceau et garde le reste.
function sansLeTemps(morceaux) {
  const texte = morceaux.map((morceau) => morceau.texte).join("");
  const estUnTemps = (debut) => /^\d+\s*(min|h)(\s*\d+(\s*min)?)?$/i.test(debut.trim());
  const separateur = texte.indexOf("·");
  if (separateur < 0) return estUnTemps(texte) ? [] : morceaux;
  if (!estUnTemps(texte.slice(0, separateur))) return morceaux;
  let aRetirer = separateur + 1; // caractères à retirer au début, jusqu'au "·" compris
  const reste = [];
  for (const morceau of morceaux) {
    if (aRetirer >= morceau.texte.length) {
      aRetirer -= morceau.texte.length;
      continue;
    }
    reste.push({ ...morceau, texte: morceau.texte.slice(aRetirer) });
    aRetirer = 0;
  }
  if (reste.length) reste[0] = { ...reste[0], texte: reste[0].texte.trimStart() };
  return reste.filter((morceau) => morceau.texte.trim() !== "");
}

function sortesDeSection(titre) {
  const nom = sansPictogramme(titre).toLowerCase();
  if (nom.startsWith("à savoir") || nom.startsWith("à lire")) return "a-savoir";
  if (nom.startsWith("ingrédients")) return "ingredients";
  if (nom.startsWith("mise en place")) return "mise-en-place";
  if (nom.startsWith("étapes")) return "etapes";
  if (nom.startsWith("astuce")) return "astuce";
  if (nom.startsWith("timing")) return "timing";
  return "autre";
}

// Les ingrédients : les groupes en gras ("Pour la sauce") puis leurs listes.
function blocsDesIngredients(blocs) {
  return blocs.map((bloc) => {
    if (bloc.type === "paragraphe") return texteRiche(bloc.texte, "p", "groupe");
    if (bloc.type === "liste" || bloc.type === "etapes") {
      const liste = element("ul");
      liste.append(...bloc.elements.map((morceaux) => texteRiche(morceaux, "li")));
      return liste;
    }
    return rendreBloc(bloc);
  });
}

// "Timing" : un tableau "Minute | Action" devient un déroulé sur une ligne verticale.
function deroule(tableau) {
  const liste = element("ol", "ligne-temps");
  for (const ligne of tableau.lignes) {
    if (ligne.length < 2) continue;
    const moment = ligne[0].map((m) => m.texte).join("").trim();
    const quand = /^\d+$/.test(moment) ? `${moment} min` : moment;
    const li = element("li");
    li.append(element("span", "t", quand), texteRiche(ligne[1], "span", "quoi"));
    liste.append(li);
  }
  return liste;
}

let recetteOuverte = null; // { titre, etapes: [morceaux], ingredients: [blocs] }
let etapeEnCours = 0;

function rendreFiche(recette, plat, entete, contenu) {
  const parties = {};
  const autres = [];
  for (const section of recette.sections) {
    const sorte = section.titre ? sortesDeSection(section.titre) : "intro";
    if (sorte === "autre" || parties[sorte]) autres.push(section);
    else parties[sorte] = section;
  }
  const listes = (section, type) => (section ? section.blocs.filter((b) => b.type === type) : []);
  const etapes = listes(parties.etapes, "etapes").flatMap((b) => b.elements);
  const ingredients = parties.ingredients ? parties.ingredients.blocs : [];
  const nbIngredients = listes(parties.ingredients, "liste").reduce((n, b) => n + b.elements.length, 0);
  recetteOuverte = { titre: recette.titre || plat.titre, etapes, ingredients };

  // En-tête : temps, nombre d'ingrédients et d'étapes, et le bouton du pas à pas.
  const resume = [recette.temps || plat.temps];
  if (nbIngredients) resume.push(`${nbIngredients}\u00a0ingrédients`);
  if (etapes.length) resume.push(etapes.length === 1 ? "1\u00a0étape" : `${etapes.length}\u00a0étapes`);
  entete.querySelector(".vue-sous-titre").textContent = insecables(resume.filter(Boolean).join(" · "));
  if (etapes.length > 0) {
    const cuisiner = bouton("bouton-principal bouton-cuisiner", "Pas à pas", ouvrirPasAPas);
    cuisiner.append(icone("i-suite"));
    entete.append(cuisiner);
  }

  const elements = [];
  const intro = parties.intro && parties.intro.blocs.find((b) => b.type === "paragraphe");
  let resumeIntro = intro ? sansEmojis(intro.texte) : [];
  if (resume[0]) resumeIntro = sansLeTemps(resumeIntro); // le temps reste s'il manque dans l'en-tête
  if (resumeIntro.length) elements.push(texteRiche(resumeIntro, "p", "fiche-intro"));

  if (parties["a-savoir"]) {
    const bloc = element("aside", "a-savoir");
    bloc.append(element("h2", null, sansPictogramme(parties["a-savoir"].titre)), ...parties["a-savoir"].blocs.map(rendreBloc));
    elements.push(bloc);
  }

  if (parties.ingredients || parties.etapes || parties["mise-en-place"]) {
    const colonnes = element("div", "recette-colonnes");
    const gauche = element("div", "ingredients");
    if (parties.ingredients) gauche.append(element("h2", null, "Ingrédients"), ...blocsDesIngredients(ingredients));
    const droite = element("div", "etapes");
    for (const sorte of ["mise-en-place", "etapes"]) {
      const section = parties[sorte];
      if (!section) continue;
      droite.append(element("h2", null, sansPictogramme(section.titre)), ...section.blocs.map(rendreBloc));
    }
    if (PAYSAGE) {
      // En paysage, les ingrédients restent visibles à gauche ; seule la fiche défile.
      $("repas-ingredients").replaceChildren(gauche);
      $("repas-ingredients").hidden = !parties.ingredients;
      colonnes.append(droite);
    } else {
      colonnes.append(gauche, droite);
    }
    elements.push(colonnes);
  }

  if (parties.astuce) {
    const bloc = element("aside", "astuce");
    bloc.append(element("h2", null, sansPictogramme(parties.astuce.titre)), ...parties.astuce.blocs.map(rendreBloc));
    elements.push(bloc);
  }

  if (parties.timing) {
    const bloc = element("section", "deroule");
    bloc.append(element("h2", "section-titre", "Déroulé"));
    for (const b of parties.timing.blocs) bloc.append(b.type === "tableau" ? deroule(b) : rendreBloc(b));
    elements.push(bloc);
  }

  for (const section of autres) {
    const bloc = element("section", "fiche-section");
    bloc.append(element("h2", null, sansPictogramme(section.titre)), ...section.blocs.map(rendreBloc));
    elements.push(bloc);
  }
  contenu.replaceChildren(...elements);
}

async function choisirPlat(rang) {
  platChoisi = rang;
  fermerPasAPas();
  afficherBandeDesJours();
  const plat = dernierRepas.semaine[rang];
  const fiche = $("repas-fiche");
  const demande = (numeroDeFiche += 1);
  recetteOuverte = null;
  $("repas-ingredients").replaceChildren();
  $("repas-ingredients").hidden = true;

  const entete = element("header", "vue-entete recette-entete");
  const titres = element("div");
  const date = dateDuPlat(plat);
  const surTitre = plat.aujourdhui ? "Ce soir" : date ? majuscule(formatDate.format(date)) : plat.jour;
  const h1 = element("h1", null, plat.titre);
  titres.append(element("p", "vue-sur-titre", surTitre), h1, element("p", "vue-sous-titre", plat.temps || ""));
  entete.append(titres);
  const message = element("p", "message-donnee");
  messageTechnique(message, dernierRepas.etat, dernierRepas.message);
  const contenu = element("div", "fiche-contenu");
  fiche.replaceChildren(entete, message, contenu);
  $("page-repas").scrollTop = 0;

  if (!plat.slug || !plat.fiche) {
    contenu.replaceChildren(element("p", "vide", "Pas de fiche pour ce plat."));
    return;
  }
  contenu.replaceChildren(element("p", "vide", "Chargement de la fiche…"));
  try {
    const reponse = await fetch(`/api/recette?slug=${encodeURIComponent(plat.slug)}`, { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const recette = await reponse.json();
    if (demande !== numeroDeFiche) return; // un autre jour a été choisi entre-temps
    if (recette.titre) h1.textContent = insecables(recette.titre);
    rendreFiche(recette, plat, entete, contenu);
  } catch (erreur) {
    if (demande !== numeroDeFiche) return;
    contenu.replaceChildren(element("p", "vide", "Fiche introuvable pour l'instant."));
  }
}

// --- Pas à pas : une étape à la fois, en très grand (D-039) ----------------------------

const TAILLE_ETAPE_PX = PAYSAGE ? 120 : 104; // design.md, section 8 : 120 px en paysage
const TAILLE_ETAPE_MIN_PX = 44;

function ouvrirPasAPas() {
  if (!recetteOuverte || recetteOuverte.etapes.length === 0) return;
  // Dans le pas à pas, "‹ Fiche" prend la place du retour à l'accueil.
  $("repas-haut").hidden = true;
  $("repas-jours").hidden = true;
  $("repas-fiche").hidden = true;
  $("repas-ingredients").hidden = true;
  $("repas-cuisine").hidden = false;
  $("cuisine-titre").textContent = insecables(recetteOuverte.titre);
  $("page-repas").scrollTop = 0;
  afficherEtape(0);
}

function fermerPasAPas() {
  $("repas-cuisine").hidden = true;
  $("repas-haut").hidden = false;
  $("repas-jours").hidden = false;
  $("repas-fiche").hidden = false;
  $("repas-ingredients").hidden = !PAYSAGE || $("repas-ingredients").children.length === 0;
}

function texteSimple(morceaux) {
  return morceaux.map((morceau) => morceau.texte).join("");
}

function afficherEtape(rang) {
  const etapes = recetteOuverte.etapes;
  etapeEnCours = Math.max(0, Math.min(etapes.length - 1, rang));
  const progression = $("cuisine-progression");
  progression.style.gridTemplateColumns = `repeat(${etapes.length}, 1fr)`;
  progression.replaceChildren(
    ...etapes.map((_, i) => element("i", i < etapeEnCours ? "fait" : i === etapeEnCours ? "actuel" : "")),
  );
  $("cuisine-numero").textContent = `Étape ${etapeEnCours + 1} sur ${etapes.length}`;
  const texte = $("cuisine-texte");
  texte.replaceChildren(texteRiche(etapes[etapeEnCours], "p"));
  const suivante = etapes[etapeEnCours + 1];
  $("cuisine-ensuite").replaceChildren(
    element("span", "discret", suivante ? "Ensuite" : "C'est la dernière étape"),
    ...(suivante ? [element("span", "suite", texteSimple(suivante))] : []),
  );
  $("cuisine-precedente").disabled = etapeEnCours === 0;
  $("cuisine-suivante").disabled = etapeEnCours === etapes.length - 1;
  // Une étape longue s'écrit plus petit, pour tenir sans défiler.
  let taille = TAILLE_ETAPE_PX;
  texte.style.fontSize = `${taille}px`;
  while (texte.scrollHeight > texte.clientHeight + 1 && taille > TAILLE_ETAPE_MIN_PX) {
    taille -= 4;
    texte.style.fontSize = `${taille}px`;
  }
}

$("cuisine-fiche").addEventListener("click", () => {
  fermerPasAPas();
  $("page-repas").scrollTop = 0;
});
$("cuisine-precedente").addEventListener("click", () => afficherEtape(etapeEnCours - 1));
$("cuisine-suivante").addEventListener("click", () => afficherEtape(etapeEnCours + 1));
$("cuisine-ingredients").addEventListener("click", () => {
  // Dans un bloc : la liste se partage en trois colonnes en paysage.
  const liste = element("div", "ingredients-liste");
  liste.append(...blocsDesIngredients(recetteOuverte ? recetteOuverte.ingredients : []));
  $("ingredients-contenu").replaceChildren(liste);
  ouvrirPanneau("panneau-ingredients");
});

function afficherRepas(repas) {
  dernierRepas = repas;
  afficherSoir();
  if (navigation.page === "repas") afficherBandeDesJours();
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
    afficherRepas({
      ...(dernierRepas || { ce_soir: null, semaine: [] }),
      etat: "injoignable",
      message: SERVEUR_INJOIGNABLE,
    });
    attente = RELECTURE_APRES_ERREUR_MS;
  }
  setTimeout(chargerRepas, attente);
}

$("zone-soir").addEventListener("click", () => {
  if (!dernierRepas || dernierRepas.semaine.length === 0) return;
  // Le jour choisi : aujourd'hui, sinon le premier jour qui n'est pas passé.
  let rang = dernierRepas.semaine.findIndex((plat) => plat.aujourdhui);
  if (rang < 0) rang = Math.max(0, dernierRepas.semaine.findIndex((plat) => !plat.passe));
  ouvrirPage("repas");
  choisirPlat(rang);
});

// --- Radio en direct (D-032) -----------------------------------------------------------

// Le son continue quand on revient à l'accueil : la balise audio est hors des pages.
// Il s'arrête quand on éteint l'écran (voir eteindre()).
const PAS_DE_VOLUME = 0.1;
const NB_RECONNEXIONS = 3;
const ATTENTE_RECONNEXION_MS = 5000;

const radio = {
  stations: [],
  station: null, // station en écoute, ou null
  essai: 0, // 0 : flux MP3 ; 1 : flux de secours (HLS)
  reconnexions: 0,
};

function son() {
  return $("radio-son");
}

function afficherRadio(texte) {
  if (texte !== undefined) $("radio-etat").textContent = texte;
  for (const carte of $("radio-stations").querySelectorAll(".station")) {
    const station = radio.stations.find((s) => s.identifiant === carte.dataset.id);
    const enCours = radio.station !== null && station === radio.station;
    carte.classList.toggle("en-cours", enCours);
    const type = carte.querySelector(".station-type");
    if (enCours) type.replaceChildren(icone("i-direct"), document.createTextNode("En direct"));
    else type.textContent = station.genre;
    carte.querySelector(".station-icone").replaceWith(icone(enCours ? "i-stop" : "i-lecture", "station-icone"));
  }
  // Case de la barre : en lecture, elle arrête la radio en un toucher.
  const case_ = document.querySelector('.case[data-case="radio"]');
  case_.classList.toggle("en-lecture", radio.station !== null);
  case_.replaceChildren(
    icone(radio.station ? "i-stop" : "i-radio"),
    element("span", null, radio.station ? `Arrêter ${radio.station.nom}` : "Radio"),
  );
  ajusterCase(case_);
  $("radio-niveau").style.width = `${Math.round(son().volume * 100)}%`;
}

function lireStation(station) {
  radio.station = station;
  radio.essai = 0;
  radio.reconnexions = 0;
  brancher();
}

function brancher() {
  const station = radio.station;
  if (!station) return;
  const audio = son();
  audio.src = radio.essai === 0 ? station.flux : station.secours;
  afficherRadio(`Connexion à ${station.nom}…`);
  audio.play().catch(() => {
    // L'erreur détaillée arrive par l'événement "error" de la balise audio.
  });
}

function arreterRadio() {
  radio.station = null;
  const audio = son();
  audio.pause();
  // Sans source, le navigateur coupe aussi le téléchargement du flux.
  audio.removeAttribute("src");
  audio.load();
  afficherRadio("");
}

function changerVolume(ecart) {
  const audio = son();
  audio.volume = Math.min(1, Math.max(0, Math.round((audio.volume + ecart) * 10) / 10));
  try {
    localStorage.setItem("volume-radio", String(audio.volume));
  } catch (erreur) {
    // Sans stockage local, le volume revient à 50 % au prochain chargement.
  }
  afficherRadio();
}

son().addEventListener("playing", () => {
  if (radio.station) afficherRadio("");
  radio.reconnexions = 0;
});
son().addEventListener("waiting", () => {
  if (radio.station) afficherRadio(`Chargement de ${radio.station.nom}…`);
});
son().addEventListener("error", () => {
  if (!radio.station) return; // erreur due à l'arrêt : rien à faire
  if (radio.essai === 0) {
    radio.essai = 1; // le MP3 ne répond pas : flux de secours
    brancher();
    return;
  }
  reconnecterPlusTard();
});
// Un direct ne finit jamais : s'il s'arrête, c'est une coupure du réseau.
son().addEventListener("ended", () => {
  if (radio.station) reconnecterPlusTard();
});

function reconnecterPlusTard() {
  if (!radio.station) return;
  if (radio.reconnexions >= NB_RECONNEXIONS) {
    const nom = radio.station.nom;
    arreterRadio();
    afficherRadio(`${nom} ne répond pas. Réessaie plus tard.`);
    return;
  }
  radio.reconnexions += 1;
  afficherRadio(`${radio.station.nom} coupée, nouvel essai dans 5 secondes…`);
  const station = radio.station;
  setTimeout(() => {
    if (radio.station === station) {
      radio.essai = 0;
      brancher();
    }
  }, ATTENTE_RECONNEXION_MS);
}

async function chargerStations() {
  try {
    const reponse = await fetch("/api/radio", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    radio.stations = (await reponse.json()).stations;
  } catch (erreur) {
    $("radio-etat").textContent = "Serveur local injoignable : stations inconnues.";
    return;
  }
  $("radio-stations").replaceChildren(
    ...radio.stations.map((station) => {
      const carte = bouton("station", null, () => {
        if (radio.station === station) arreterRadio();
        else lireStation(station);
      });
      carte.dataset.id = station.identifiant;
      carte.append(
        element("span", "station-nom", station.nom),
        element("span", "station-type", station.genre),
        icone("i-lecture", "station-icone"),
      );
      const li = element("li");
      li.append(carte);
      return li;
    }),
  );
  afficherRadio();
}

{
  let volume = 0.5;
  try {
    const garde = parseFloat(localStorage.getItem("volume-radio"));
    if (!Number.isNaN(garde)) volume = Math.min(1, Math.max(0, garde));
  } catch (erreur) {
    // Pas de stockage local : 50 %.
  }
  son().volume = volume;
}

$("radio-moins").addEventListener("click", () => changerVolume(-PAS_DE_VOLUME));
$("radio-plus").addEventListener("click", () => changerVolume(PAS_DE_VOLUME));

// --- Courses : ajouter un article à la prochaine liste ---------------------------------

// Petit clavier de secours, au cas où le clavier virtuel du Pi ne s'ouvre pas.
// AZERTY, avec œ, â, ô et les chiffres en plus (D-039), le 0 après le 9 (D-042) ;
// l'ordre des lettres ne change pas.
const TOUCHES = [
  ["a", "z", "e", "r", "t", "y", "u", "i", "o", "p"],
  ["q", "s", "d", "f", "g", "h", "j", "k", "l", "m"],
  ["w", "x", "c", "v", "b", "n", "'", "-", "é", "è"],
  ["à", "â", "ç", "ê", "ô", "ù", "œ", "æ", "ø", "å"],
  ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
];

let envoiEnCours = false;

function afficherCourses(courses) {
  const liste = $("courses-liste");
  // Le nombre d'articles au-dessus de la liste (D-042).
  const nombre = courses.articles.length;
  $("courses-titre").textContent =
    nombre === 0 ? "Déjà dans la liste" : `Déjà dans la liste · ${nombre}\u00a0article${nombre > 1 ? "s" : ""}`;
  if (courses.articles.length === 0) {
    const vide = courses.etat === "ok" ? "La liste est vide." : courses.message;
    liste.replaceChildren(element("li", "vide", vide));
    return;
  }
  liste.replaceChildren(
    ...courses.articles.map((article) => {
      const ligne = element("li");
      ligne.append(
        element("span", null, article.texte),
        element("span", "discret", article.date ? article.date.slice(0, 5) : ""),
        bouton("bouton-secondaire", "Retirer", () => envoyerCourses("retirer", { texte: article.texte, date: article.date })),
      );
      return ligne;
    }),
  );
}

async function chargerCourses() {
  try {
    const reponse = await fetch("/api/courses?relire=1", { cache: "no-store" });
    if (reponse.ok) afficherCourses(await reponse.json());
  } catch (erreur) {
    $("courses-annonce").textContent = SERVEUR_INJOIGNABLE;
  }
}

async function envoyerCourses(action, donnees) {
  if (envoiEnCours) return;
  envoiEnCours = true;
  $("courses-ajouter").disabled = true;
  const annonce = $("courses-annonce");
  annonce.classList.remove("erreur");
  annonce.textContent = action === "ajouter" ? "Ajout en cours…" : "Retrait en cours…";
  try {
    const reponse = await fetch(`/api/courses/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(donnees),
    });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const resultat = await reponse.json();
    annonce.textContent = insecables(resultat.annonce || "");
    annonce.classList.toggle("erreur", !resultat.ok);
    afficherCourses(resultat);
    // L'article tapé reste dans le champ si l'ajout a échoué : on peut réessayer.
    if (action === "ajouter" && resultat.ok) $("courses-article").value = "";
  } catch (erreur) {
    annonce.textContent = "Serveur local injoignable : rien n'a changé. Réessaie.";
    annonce.classList.add("erreur");
  } finally {
    envoiEnCours = false;
    $("courses-ajouter").disabled = false;
  }
}

// Le clavier, pour les Courses et pour l'Agenda (4q) : le même code, construit une fois dans
// chaque vue. La dernière rangée : "Maj", la virgule, "Espace" et "Effacer". "Maj" pleine :
// la prochaine lettre est une majuscule, puis tout revient en minuscules ; un second toucher
// l'annule. Elle change seulement le texte des touches : le clavier n'est jamais reconstruit
// sous le doigt. cible : { lire(), ecrire(texte), bloque() } ; majAuDebut : "Maj" revient
// quand le champ est vidé (Agenda), pas dans les Courses, où les articles s'écrivent en
// minuscules.
const LONGUEUR_TEXTE = 80; // un article, un titre ou un lieu : 80 caractères au plus

function construireClavier(noeud, cible, majAuDebut) {
  const clavier = { maj: false, lettres: [], toucheMaj: null };
  const montrer = () => {
    for (const [touche, lettre] of clavier.lettres) touche.textContent = clavier.maj ? lettre.toUpperCase() : lettre;
    clavier.toucheMaj.classList.toggle("choisi", clavier.maj);
    clavier.toucheMaj.setAttribute("aria-pressed", String(clavier.maj));
  };
  clavier.mettreMaj = (active) => {
    clavier.maj = active;
    montrer();
  };
  const bloque = () => (cible.bloque ? cible.bloque() : false);
  const taper = (caractere) => {
    const texte = cible.lire();
    if (bloque() || texte.length >= LONGUEUR_TEXTE) return;
    if (caractere === " " && (!texte || texte.endsWith(" "))) return;
    const maj = clavier.maj;
    clavier.mettreMaj(false); // après un seul caractère, tout revient en minuscules
    cible.ecrire(texte + (maj ? caractere.toUpperCase() : caractere));
  };
  for (const rangee of TOUCHES) {
    const ligne = element("div");
    for (const lettre of rangee) {
      const touche = bouton(null, lettre, () => taper(lettre));
      clavier.lettres.push([touche, lettre]);
      ligne.append(touche);
    }
    noeud.append(ligne);
  }
  const bas = element("div", "clavier-bas");
  clavier.toucheMaj = bouton("deux", "Maj", () => {
    if (!bloque()) clavier.mettreMaj(!clavier.maj);
  });
  bas.append(
    clavier.toucheMaj,
    bouton(null, ",", () => taper(",")),
    bouton("cinq", "Espace", () => taper(" ")),
    bouton("deux", "Effacer", () => {
      if (bloque()) return;
      const texte = cible.lire().slice(0, -1);
      if (majAuDebut && !texte) clavier.mettreMaj(true);
      cible.ecrire(texte);
    }),
  );
  noeud.append(bas);
  montrer();
  return clavier;
}

// Un champ dont le texte change par programme montre son début : on le fait défiler
// jusqu'à la fin, pour voir la dernière lettre tapée.
function montrerLaFin(champ) {
  champ.scrollLeft = champ.scrollWidth;
}

function construireClavierCourses() {
  const champ = $("courses-article");
  construireClavier($("clavier"), {
    lire: () => champ.value,
    ecrire: (texte) => {
      champ.value = texte;
      montrerLaFin(champ);
    },
  }, false);
}

$("courses-formulaire").addEventListener("submit", (evenement) => {
  evenement.preventDefault();
  envoyerCourses("ajouter", { article: $("courses-article").value });
});

// --- Barre du bas ----------------------------------------------------------------------

document.querySelector('.case[data-case="accueil"]').addEventListener("click", retourAccueil);

document.querySelector('.case[data-case="courses"]').addEventListener("click", () => {
  if (navigation.page === "courses" && !navigation.panneau) return;
  $("courses-annonce").textContent = "";
  $("courses-annonce").classList.remove("erreur");
  ouvrirPage("courses");
  chargerCourses();
});

document.querySelector('.case[data-case="radio"]').addEventListener("click", () => {
  if (radio.station) arreterRadio(); // en lecture : la case arrête le son
  else if (navigation.panneau === "panneau-radio") fermerPanneau();
  else ouvrirPanneau("panneau-radio");
});

// La case des minuteurs ouvre le panneau. Elle n'arrête rien, au contraire de la case Radio.
document.querySelector('.case[data-case="minuteur"]').addEventListener("click", () => {
  if (navigation.panneau === "panneau-minuteur") fermerPanneau();
  else ouvrirMinuteur();
});

// --- Quitter Tavla (D-045) : appui long de 2 s sur "Éteindre", dans l'application -------

// Le serveur dit si la page est dans la fenêtre de Tavla (/api/ecran, voir
// synchroniserEcran). Dans un navigateur, "Éteindre" fait seulement ce qu'il faisait.
let dansApplication = false;
const APPUI_LONG_MS = 2000;
const FERMETURE_AUTO_QUITTER_MS = 30 * 1000;
const AIDE_QUITTER = "Pour rouvrir Tavla, touche son icône.";
const caseEteindre = document.querySelector('.case[data-case="eteindre"]');
const appuiLong = { minuterie: null, doigt: null, fait: false };
let fermetureQuitter = null;
let doigtPoseDansQuitter = false;
let fermetureEnCours = false;

function annulerAppuiLong() {
  clearTimeout(appuiLong.minuterie);
  appuiLong.minuterie = null;
  appuiLong.doigt = null;
}

caseEteindre.addEventListener("pointerdown", (evenement) => {
  appuiLong.fait = false;
  annulerAppuiLong();
  if (!dansApplication || !evenement.isPrimary) return;
  appuiLong.doigt = evenement.pointerId;
  appuiLong.minuterie = setTimeout(() => {
    appuiLong.minuterie = null;
    appuiLong.fait = true;
    ouvrirQuitter();
  }, APPUI_LONG_MS);
});
// Le doigt glisse hors du bouton avant les 2 s : rien ne se passe.
caseEteindre.addEventListener("pointermove", (evenement) => {
  if (appuiLong.minuterie === null || evenement.pointerId !== appuiLong.doigt) return;
  const r = caseEteindre.getBoundingClientRect();
  const dehors = evenement.clientX < r.left || evenement.clientX > r.right || evenement.clientY < r.top || evenement.clientY > r.bottom;
  if (dehors) annulerAppuiLong();
});
caseEteindre.addEventListener("pointerleave", annulerAppuiLong);
caseEteindre.addEventListener("pointercancel", annulerAppuiLong);
caseEteindre.addEventListener("pointerup", () => {
  annulerAppuiLong();
  // Le click qui suit un appui long arrive tout de suite ; s'il ne vient pas, on oublie.
  if (appuiLong.fait) setTimeout(() => (appuiLong.fait = false), 500);
});
caseEteindre.addEventListener("click", () => {
  // Après un appui long, relever le doigt n'éteint pas l'écran.
  if (appuiLong.fait) {
    appuiLong.fait = false;
    return;
  }
  eteindre();
});

function remettreQuitter() {
  fermetureEnCours = false;
  const oui = $("quitter-oui");
  oui.classList.remove("en-cours");
  oui.querySelector(".choix-type").textContent = texteQuitterOui();
  const non = $("quitter-non");
  non.classList.remove("en-attente");
  non.disabled = false;
  const aide = $("quitter-aide");
  aide.classList.remove("echec");
  aide.replaceChildren(document.createTextNode(AIDE_QUITTER));
}

function ouvrirQuitter() {
  remettreQuitter();
  doigtPoseDansQuitter = false;
  ouvrirPanneau("panneau-quitter");
  afficherQuitterMinuteurs();
  relancerFermetureQuitter();
}

// Un minuteur tourne : quitter l'arrête, et le panneau le dit (4o).
function texteQuitterOui() {
  return minuteursEnCours().length > 0 ? "Fermer Tavla et arrêter les minuteurs" : "Fermer Tavla sur cet écran";
}

function afficherQuitterMinuteurs() {
  const nombre = minuteursEnCours().length;
  const ligne = $("quitter-minuteurs");
  ligne.hidden = nombre === 0;
  const texte = nombre === 1
    ? "1 minuteur tourne : il ne sonnera pas si tu quittes."
    : `${nombre} minuteurs tournent : ils ne sonneront pas si tu quittes.`;
  if (nombre > 0 && ligne.dataset.texte !== texte) {
    ligne.dataset.texte = texte;
    ligne.replaceChildren(icone("i-alerte"), document.createTextNode(texte));
  }
  if (!fermetureEnCours) $("quitter-oui").querySelector(".choix-type").textContent = texteQuitterOui();
}

// Le panneau se ferme seul après 30 secondes sans toucher.
function relancerFermetureQuitter() {
  clearTimeout(fermetureQuitter);
  fermetureQuitter = setTimeout(() => {
    if (navigation.panneau === "panneau-quitter" && !fermetureEnCours) fermerPanneau();
  }, FERMETURE_AUTO_QUITTER_MS);
}

// Un bouton du panneau ne compte que si un doigt s'y est posé après l'ouverture : le doigt
// de l'appui long, en se relevant, ne touche rien. Un click du clavier (detail 0) compte.
$("panneau-quitter").addEventListener("pointerdown", () => {
  doigtPoseDansQuitter = true;
  relancerFermetureQuitter();
});
$("quitter-non").addEventListener("click", (evenement) => {
  if (doigtPoseDansQuitter || evenement.detail === 0) fermerPanneau();
});
$("quitter-oui").addEventListener("click", (evenement) => {
  if (doigtPoseDansQuitter || evenement.detail === 0) quitterTavla();
});

// "Quitter" : la radio s'arrête, puis le serveur ferme la fenêtre, comme sa croix
// (minuteurs, serveur, fenêtre).
async function quitterTavla() {
  if (fermetureEnCours) return;
  fermetureEnCours = true;
  clearTimeout(fermetureQuitter);
  arreterRadio();
  const oui = $("quitter-oui");
  oui.classList.add("en-cours");
  oui.querySelector(".choix-type").textContent = "Fermeture…";
  const non = $("quitter-non");
  non.classList.add("en-attente");
  non.disabled = true;
  try {
    const reponse = await fetch("/api/quitter", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (reponse.ok) return; // la fenêtre se ferme
  } catch (erreur) {
    // Serveur injoignable : le message ci-dessous.
  }
  remettreQuitter();
  const aide = $("quitter-aide");
  aide.classList.add("echec");
  aide.replaceChildren(icone("i-alerte"), document.createTextNode("Tavla ne s'est pas fermée. Réessaie."));
  relancerFermetureQuitter();
}

// Un texte de la barre sur plus de deux lignes à 30 px passe en 26 px (design.md, section 8) :
// "Arrêter Mon petit France Inter" tient alors sur deux lignes.
function ajusterCase(case_) {
  // Pas le nom ni "+ 1 autre" d'un minuteur, qui restent sur une ligne.
  const texte = case_.querySelector(":scope > span:not(.m-nom):not(.m-autres)");
  if (!texte) return;
  texte.classList.remove("long");
  if (texte.offsetHeight > parseFloat(getComputedStyle(texte).lineHeight) * 2 + 2) texte.classList.add("long");
}

// --- Minuteurs (4o, D-048 à D-050) -----------------------------------------------------

// Lancés depuis la case "Minuteur" de la barre, jamais depuis une recette : une durée toute
// prête, ou un temps saisi avec les secondes. Sans nom : un minuteur s'appelle par sa durée.
// Le serveur garde l'heure de fin de chacun (/api/minuteurs) : recharger la page ne perd
// rien. La page compte le temps qui reste avec sa propre horloge, recalée sur celle du
// serveur. Un minuteur sonne quand son heure de fin est passée : tout l'écran devient jaune,
// jusqu'au toucher.
const DUREES_PRETES = [60, 120, 180, 240, 300, 360, 405, 480, 600, 900]; // en secondes (D-050)
const TOUCHES_SAISIE = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "00", "0", "Effacer"];
const CHIFFRES_AU_PLUS = 5; // H MM SS : 9 h 99 min 99 s au plus, comme le serveur
const MINUTEURS_AU_PLUS = 4;
const RELECTURE_MINUTEURS_MS = 5 * 1000;
const SONNERIE_SANS_TOUCHER_MS = 500; // le doigt qui touchait autre chose n'arrête rien
const CONSIGNE_PRETES = "Lancer tout de suite";
const MESSAGE_PLEIN = "Quatre minuteurs au plus : arrêtes-en un d'abord.";
const MESSAGE_INJOIGNABLE = "Serveur local injoignable : rien n'a changé. Réessaie.";

const minuteurs = {
  liste: [], // du premier au dernier à sonner : { id, nom, fin, debut (ms), sonne }
  arretes: [], // "Remettre" : { id, nom, fin, jusqua (ms) }
  ecart: 0, // heure du serveur moins heure de la page, en ms
  chiffres: "", // le temps saisi, chiffre par chiffre : "130" pour 1 min 30
  message: "", // erreur montrée à la place de "Lancer tout de suite"
  file: Promise.resolve(), // les actions partent l'une après l'autre
  changements: 0, // une lecture partie avant une action ne compte pas
  lancement: false, // un second toucher sur une durée ne lance pas un second minuteur
  cles: {}, // ce qui est dessiné, par zone : on ne redessine que ce qui a changé
};

const sonnerie = {
  ids: [], // ceux qui sonnent à l'écran, dans l'ordre
  sansToucherJusqua: 0,
  doigtPose: false, // un doigt s'est posé sur l'écran jaune après les 500 ms
};

function maintenantServeur() {
  return Date.now() + minuteurs.ecart;
}

// Le nom d'un minuteur, comme le serveur : "45 s", "1 min 30", "12 min", "1 h 45". À partir
// d'une heure, les secondes ne s'écrivent que sur "Lancer" (complet) : "1 h 45 min 30".
function libelleDuree(secondes, complet = false) {
  const heures = Math.floor(secondes / 3600);
  const minutes = Math.floor((secondes % 3600) / 60);
  const reste = secondes % 60;
  const deux = (n) => String(n).padStart(2, "0");
  if (heures) {
    if (complet && reste) return `${heures}\u00a0h\u00a0${deux(minutes)}\u00a0min\u00a0${deux(reste)}`;
    return `${heures}\u00a0h${minutes ? `\u00a0${deux(minutes)}` : ""}`;
  }
  if (minutes) return `${minutes}\u00a0min${reste ? `\u00a0${deux(reste)}` : ""}`;
  return `${reste}\u00a0s`;
}

// Les chiffres se rangent par la droite : secondes, puis minutes, puis heures. "130" donne
// 1 min 30 ; "90" donne 90 secondes, soit 1 min 30 aussi.
function secondesSaisies(chiffres = minuteurs.chiffres) {
  const x = chiffres.padStart(CHIFFRES_AU_PLUS, "0");
  return Number(x[0]) * 3600 + Number(x.slice(1, 3)) * 60 + Number(x.slice(3));
}

// Un 0 ou 00 en premier ne fait rien ; un sixième chiffre non plus. "Effacer" enlève le
// dernier. Deux touchers rapides sur la même touche comptent deux fois.
function taper(touche) {
  if (touche === "Effacer") {
    minuteurs.chiffres = minuteurs.chiffres.slice(0, -1);
  } else if (minuteurs.liste.length < MINUTEURS_AU_PLUS) {
    const chiffres = (minuteurs.chiffres + touche).replace(/^0+/, "");
    if (chiffres.length <= CHIFFRES_AU_PLUS) minuteurs.chiffres = chiffres;
  }
  afficherMinuteurs();
}

// "5:12", sans zéro devant ; "1 h 47" à partir d'une heure.
function texteReste(ms) {
  const secondes = Math.max(0, Math.ceil(ms / 1000));
  if (secondes >= 3600) {
    return `${Math.floor(secondes / 3600)}\u00a0h\u00a0${String(Math.floor((secondes % 3600) / 60)).padStart(2, "0")}`;
  }
  return `${Math.floor(secondes / 60)}:${String(secondes % 60).padStart(2, "0")}`;
}

function minuteursEnCours(maintenant = maintenantServeur()) {
  return minuteurs.liste.filter((m) => m.fin > maintenant);
}

function minuteursQuiSonnent(maintenant = maintenantServeur()) {
  return minuteurs.liste.filter((m) => m.fin <= maintenant);
}

function recevoirMinuteurs(etat, envoyeA) {
  // Même machine en général : l'écart reste près de zéro.
  minuteurs.ecart = etat.maintenant - (envoyeA + Date.now()) / 2;
  minuteurs.liste = etat.minuteurs;
  minuteurs.arretes = etat.arretes;
  afficherMinuteurs();
}

async function chargerMinuteurs() {
  const changements = minuteurs.changements;
  const envoyeA = Date.now();
  try {
    const reponse = await fetch("/api/minuteurs", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const etat = await reponse.json();
    if (minuteurs.changements === changements) recevoirMinuteurs(etat, envoyeA);
  } catch (erreur) {
    // Serveur injoignable : les minuteurs connus continuent de compter.
  }
}

function envoyerMinuteur(action, donnees) {
  minuteurs.changements += 1;
  const envoi = minuteurs.file.then(() => envoyerMaintenant(action, donnees));
  minuteurs.file = envoi;
  return envoi;
}

async function envoyerMaintenant(action, donnees) {
  const envoyeA = Date.now();
  try {
    const reponse = await fetch(`/api/minuteurs/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(donnees),
    });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const etat = await reponse.json();
    minuteurs.changements += 1;
    minuteurs.message = etat.ok ? "" : etat.message || "";
    recevoirMinuteurs(etat, envoyeA);
    return etat;
  } catch (erreur) {
    minuteurs.message = MESSAGE_INJOIGNABLE;
    afficherMinuteurs();
    return null;
  }
}

// Une durée toute prête, ou "Lancer" : le minuteur part et le panneau se ferme. Un second
// toucher pendant l'envoi ne lance pas un second minuteur.
async function lancerMinuteur(secondes) {
  if (minuteurs.lancement || !secondes) return;
  minuteurs.lancement = true;
  try {
    const etat = await envoyerMinuteur("lancer", { secondes });
    if (etat && etat.ok) {
      minuteurs.chiffres = "";
      if (navigation.panneau === "panneau-minuteur") fermerPanneau();
    }
  } finally {
    minuteurs.lancement = false;
  }
}

// À chaque ouverture, la saisie est vide.
function ouvrirMinuteur() {
  minuteurs.chiffres = "";
  minuteurs.message = "";
  ouvrirPanneau("panneau-minuteur");
  afficherMinuteurs();
}

// --- La case de la barre : le temps qui reste, en grand ---

function afficherCaseMinuteur(enCours, maintenant) {
  const case_ = document.querySelector('.case[data-case="minuteur"]');
  const nombre = enCours.length;
  const lignes = PAYSAGE && nombre > 1; // en paysage : deux lignes "temps, nom"
  const cle = JSON.stringify([lignes, enCours.slice(0, lignes ? 2 : 1).map((m) => [m.id, m.nom]), nombre]);
  if (minuteurs.cles.case !== cle) {
    minuteurs.cles.case = cle;
    const autres = (n) => element("span", "m-autres", `+ ${n} ${n === 1 ? "autre" : "autres"}`);
    if (nombre === 0) {
      case_.replaceChildren(icone("i-minuteur"), element("span", null, "Minuteur"));
    } else if (lignes) {
      const grille = element("div", "m-lignes");
      for (const m of enCours.slice(0, 2)) grille.append(element("b", "m-reste"), element("span", null, m.nom));
      case_.replaceChildren(grille, ...(nombre > 2 ? [autres(nombre - 2)] : []));
    } else {
      const nom = element("span", "m-nom");
      nom.append(icone("i-minuteur"), document.createTextNode(insecables(enCours[0].nom)));
      case_.replaceChildren(element("b", "m-temps m-reste"), nom, ...(nombre > 1 ? [autres(nombre - 1)] : []));
    }
    case_.classList.toggle("serree", nombre > 1);
    ajusterCase(case_);
  }
  case_.querySelectorAll(".m-reste").forEach((temps, rang) => {
    temps.textContent = texteReste(enCours[rang].fin - maintenant);
    temps.classList.toggle("en-heures", temps.textContent.includes("h"));
  });
}

// --- Le panneau : les durées toutes prêtes, la saisie, la liste "En cours" ---

// Construit une fois : les touches ne sont jamais redessinées sous le doigt.
function construirePanneauMinuteur() {
  $("minuteur-pretes").replaceChildren(
    ...DUREES_PRETES.map((secondes) => {
      const li = element("li");
      li.append(bouton(null, libelleDuree(secondes), () => lancerMinuteur(secondes)));
      return li;
    }),
  );
  $("minuteur-touches").replaceChildren(
    ...TOUCHES_SAISIE.map((touche) => {
      const choix = bouton(touche === "Effacer" ? "effacer" : null, touche, () => taper(touche));
      choix.dataset.touche = touche;
      return choix;
    }),
  );
  $("minuteur-lancer").addEventListener("click", () => lancerMinuteur(secondesSaisies()));
}

// Le temps saisi, en grand, avec ses unités : les chiffres tapés sont foncés, les zéros pas
// encore tapés sont gris. "Lancer" le répète en clair, et reste pâle sans temps.
function afficherSaisie(plein) {
  const chiffres = minuteurs.chiffres;
  const cle = `${chiffres}|${plein}`;
  if (minuteurs.cles.saisie === cle) return;
  minuteurs.cles.saisie = cle;
  const n = chiffres.length;
  const x = chiffres.padStart(CHIFFRES_AU_PLUS, "0");
  // Un chiffre est foncé s'il a été tapé : son rang est compté depuis la droite.
  const chiffresDe = (texte, rangDroite) =>
    [...texte].map((chiffre, i) => element("span", rangDroite + texte.length - i <= n ? "tape" : null, chiffre));
  const unite = (mot, rang) => element("i", n >= rang ? "tape" : null, mot);
  const saisi = $("minuteur-saisi");
  saisi.classList.toggle("avec-heures", n > 4);
  saisi.replaceChildren(
    ...(n > 4 ? [...chiffresDe(x[0], 4), unite("h", 5)] : []),
    ...chiffresDe(n >= 4 ? x.slice(1, 3) : x.slice(2, 3), 2),
    unite("min", 3),
    ...chiffresDe(x.slice(3), 0),
    unite("s", 1),
  );
  const secondes = secondesSaisies(chiffres);
  const lancer = $("minuteur-lancer");
  lancer.classList.toggle("vide", secondes === 0);
  lancer.disabled = secondes === 0 || plein;
  lancer.replaceChildren(document.createTextNode("Lancer"), ...(secondes ? [element("small", null, libelleDuree(secondes, true))] : []));
}

function ligneMinuteur(m) {
  const ligne = element("li");
  const texte = element("div");
  texte.append(element("div", "nom", m.nom), element("div", "fin"));
  ligne.append(
    texte,
    element("span", "reste"),
    bouton("bouton-secondaire", "+ 1 min", () => envoyerMinuteur("ajouter", { id: m.id, minutes: 1 })),
    bouton("bouton-secondaire", "Arrêter", () => envoyerMinuteur("arreter", { id: m.id })),
  );
  return ligne;
}

// Arrêté par erreur : "Remettre" pendant 10 secondes, au lieu d'une question avant.
function ligneArrete(a) {
  const ligne = element("li", "arrete");
  ligne.append(element("div", "nom", `${a.nom}\u00a0: arrêté`), bouton("bouton-secondaire", "Remettre", () => envoyerMinuteur("remettre", { id: a.id })));
  return ligne;
}

function afficherPanneauMinuteur(enCours, maintenant) {
  const plein = minuteurs.liste.length >= MINUTEURS_AU_PLUS;
  const panneau = $("panneau-minuteur");
  panneau.classList.toggle("plein", plein);
  // Quatre minuteurs : tout pâlit, et seul "Effacer" marche encore.
  for (const choix of $("minuteur-pretes").querySelectorAll("button")) choix.disabled = plein;
  for (const touche of $("minuteur-touches").querySelectorAll("button:not(.effacer)")) touche.disabled = plein;
  afficherSaisie(plein);
  const consigne = $("minuteur-consigne");
  const message = minuteurs.message || (plein ? MESSAGE_PLEIN : CONSIGNE_PRETES);
  if (consigne.dataset.message !== message) {
    consigne.dataset.message = message;
    consigne.classList.toggle("echec", Boolean(minuteurs.message));
    consigne.replaceChildren(...(minuteurs.message ? [icone("i-alerte")] : []), document.createTextNode(message));
  }
  // La ligne arrêtée reste à sa place. Quand quatre tournent, "Remettre" ne servirait à
  // rien : elle s'en va.
  const arretes = plein ? [] : minuteurs.arretes.filter((a) => a.jusqua > maintenant);
  const lignes = [...enCours, ...arretes.map((a) => ({ ...a, arrete: true }))].sort((a, b) => a.fin - b.fin || a.id - b.id);
  const cle = JSON.stringify(lignes.map((m) => [m.id, m.nom, Boolean(m.arrete)]));
  if (minuteurs.cles.panneau !== cle) {
    minuteurs.cles.panneau = cle;
    $("minuteur-liste").replaceChildren(...lignes.map((m) => (m.arrete ? ligneArrete(m) : ligneMinuteur(m))));
  }
  $("minuteur-aucun").hidden = lignes.length > 0;
  const tournent = lignes.filter((m) => !m.arrete);
  $("minuteur-liste").querySelectorAll("li:not(.arrete)").forEach((ligne, rang) => {
    const m = tournent[rang];
    ligne.querySelector(".fin").textContent = `sonne à ${formatHeure.format(new Date(m.fin))}`;
    ligne.querySelector(".reste").textContent = texteReste(m.fin - maintenant);
  });
}

// --- La sonnerie : tout l'écran en jaune ---

function boutonSonnerie(texte, action) {
  const choix = bouton(null, texte, (evenement) => {
    if (sonnerie.doigtPose || evenement.detail === 0) action();
  });
  return choix;
}

// "Minuteur" en haut, la durée en très grand, puis l'heure du lancement : deux minuteurs de
// même durée se distinguent par elle.
function articleFini(m) {
  const article = element("article", "fini");
  const haut = element("p", "quoi-haut");
  haut.append(icone("i-minuteur"), element("span", "plat-nom", "Minuteur"), element("span", "fini-a"));
  const encore = element("div", "encore");
  // "+ 1 min" et "+ 5 min" repartent de maintenant, et changent le nom.
  encore.append(
    boutonSonnerie("+ 1 min", () => prolongerSonnerie(m.id, 1)),
    boutonSonnerie("+ 5 min", () => prolongerSonnerie(m.id, 5)),
  );
  article.append(haut, element("h1", "fini-nom", m.nom), element("p", "fini-texte", `Lancé à ${formatHeure.format(new Date(m.debut))}`), encore);
  return article;
}

function texteFini(m, maintenant) {
  const minutes = Math.floor((maintenant - m.fin) / 60000);
  return minutes < 1 ? "Fini à l'instant" : `Fini il y a ${libelleDuree(minutes * 60)}`;
}

function afficherSonnerie(sonnent, maintenant) {
  const ids = sonnent.map((m) => m.id);
  const avant = sonnerie.ids;
  if (ids.join(",") !== avant.join(",")) {
    sonnerie.ids = ids;
    // Un minuteur de plus : les boutons bougent, les touchers des 500 ms suivantes ne
    // comptent pas, et seul un doigt posé après compte.
    if (ids.some((id) => !avant.includes(id))) {
      sonnerie.sansToucherJusqua = Date.now() + SONNERIE_SANS_TOUCHER_MS;
      sonnerie.doigtPose = false;
    }
    const finis = $("sonnerie-finis");
    finis.className = `finis n${Math.min(3, sonnent.length)}`;
    finis.replaceChildren(...sonnent.map(articleFini));
    $("sonnerie-arreter").textContent = sonnent.length === 1 ? "Arrêter" : sonnent.length === 2 ? "Arrêter les deux" : "Tout arrêter";
    const visible = sonnent.length > 0;
    if (visible && avant.length === 0) commencerSonnerie();
    $("sonnerie").hidden = !visible;
    // La radio se tait pendant la sonnerie, puis revient au même volume.
    son().muted = visible;
  }
  $("sonnerie-finis").querySelectorAll(".fini-a").forEach((texte, rang) => {
    texte.textContent = texteFini(sonnent[rang], maintenant);
  });
}

// L'écran éteint se rallume en jaune ; au toucher, il montre l'accueil (eteindre() y est
// revenu). La sonnerie ne compte pas comme un toucher (retour à l'accueil, D-020).
function commencerSonnerie() {
  if (!$("veille").hidden) {
    montrerVeille(false);
    fetch("/api/ecran/allumer", { method: "POST" }).catch(() => {});
    setTimeout(chargerTransportsUneFois, RELECTURE_DEPARTS_APRES_RALLUMAGE_MS);
  }
}

function prolongerSonnerie(id, minutes) {
  // Tout de suite à l'écran, puis chez le serveur.
  minuteurs.changements += 1;
  const m = minuteurs.liste.find((x) => x.id === id);
  if (m) m.fin = maintenantServeur() + minutes * 60000;
  afficherMinuteurs();
  envoyerMinuteur("ajouter", { id, minutes });
}

function arreterSonnerie() {
  const ids = [...sonnerie.ids];
  if (ids.length === 0) return;
  minuteurs.changements += 1;
  minuteurs.liste = minuteurs.liste.filter((m) => !ids.includes(m.id));
  afficherMinuteurs();
  envoyerMinuteur("arreter-sonnerie", { ids });
}

$("sonnerie").addEventListener("pointerdown", () => {
  if (Date.now() >= sonnerie.sansToucherJusqua) sonnerie.doigtPose = true;
});
$("sonnerie-arreter").addEventListener("click", (evenement) => {
  if (sonnerie.doigtPose || evenement.detail === 0) arreterSonnerie();
});

// --- Le son : fabriqué dans la page (sons.js), joué par le navigateur ---

// Planifié d'avance dans l'horloge du son : il part à l'heure même si la page est cachée
// ou ralentie. 3 minutes de motif, puis un rappel chaque minute jusqu'à 15 minutes. Un
// minuteur qui sonne pendant qu'un autre sonne reprend les 3 minutes. Le volume ne dépend
// pas de celui de la radio, seulement de celui de l'appareil.
const SONNE_EN_CONTINU_MS = 3 * 60 * 1000;
const RAPPELS_JUSQUA_MIN = 15;
const VOLUME_SONNERIE = 0.8;
const DERIVE_MAXIMUM_S = 0.5;

const audio = { contexte: null, sons: null, bus: null, sources: [], cle: "", base: null, reprise: null };

// Les morceaux de son à jouer, en ms (heure du serveur) : le motif en boucle de "debut" à
// "fin", et les rappels. "fins" : les heures de fin, dans l'ordre.
function morceauxDeSonnerie(fins, maintenant, dureeRappel) {
  const morceaux = [];
  fins.forEach((fin, rang) => {
    const suivant = rang + 1 < fins.length ? fins[rang + 1] : Infinity;
    const finDuMotif = Math.min(fin + SONNE_EN_CONTINU_MS, suivant);
    if (finDuMotif > maintenant) morceaux.push({ rappel: false, debut: fin, fin: finDuMotif });
    for (let minute = 4; minute <= RAPPELS_JUSQUA_MIN; minute += 1) {
      const debut = fin + minute * 60000;
      if (debut < suivant && debut + dureeRappel > maintenant) morceaux.push({ rappel: true, debut });
    }
  });
  return morceaux;
}

function contexteAudio() {
  if (audio.contexte) return audio.contexte;
  const Contexte = window.AudioContext || window.webkitAudioContext;
  if (!Contexte || typeof fabriquerSon !== "function") return null;
  try {
    audio.contexte = new Contexte();
    audio.sons = fabriquerSon(audio.contexte); // "Cloche" (D-052)
  } catch (erreur) {
    audio.contexte = null;
    return null;
  }
  audio.contexte.addEventListener("statechange", () => planifierSonnerie(true));
  return audio.contexte;
}

function couperLeSon() {
  for (const source of audio.sources) {
    try {
      source.stop();
    } catch (erreur) {
      // Déjà fini.
    }
  }
  audio.sources = [];
  if (audio.bus) audio.bus.disconnect();
  audio.bus = null;
  audio.base = null;
}

function planifierSonnerie(forcer = false) {
  const contexte = audio.contexte;
  if (!contexte) return;
  const maintenant = maintenantServeur();
  const fins = minuteurs.liste.map((m) => m.fin).sort((a, b) => a - b);
  // Le son ne tourne que pendant les minuteurs. Le navigateur le garde muet tant que
  // personne n'a touché la page : resume() attend alors, le prochain toucher le débloque.
  if (fins.length > 0 && contexte.state === "suspended" && !audio.reprise) {
    audio.reprise = contexte.resume().catch(() => {}).finally(() => (audio.reprise = null));
  }
  if (fins.length === 0 && contexte.state === "running" && navigation.panneau !== "panneau-minuteur") {
    contexte.suspend().catch(() => {});
  }
  const cle = `${contexte.state}|${fins.join(",")}`;
  const derive = audio.base ? Math.abs(contexte.currentTime - (audio.base.temps + (maintenant - audio.base.moment) / 1000)) : 0;
  if (!forcer && cle === audio.cle && derive < DERIVE_MAXIMUM_S) return;
  audio.cle = cle;
  couperLeSon();
  if (contexte.state !== "running" || fins.length === 0) return;
  const bus = contexte.createGain();
  bus.gain.value = VOLUME_SONNERIE;
  bus.connect(contexte.destination);
  audio.bus = bus;
  audio.base = { temps: contexte.currentTime, moment: maintenant };
  const enSecondes = (ms) => audio.base.temps + (ms - maintenant) / 1000;
  for (const morceau of morceauxDeSonnerie(fins, maintenant, audio.sons.rappel.duration * 1000)) {
    const source = contexte.createBufferSource();
    source.buffer = morceau.rappel ? audio.sons.rappel : audio.sons.motif;
    source.connect(bus);
    const debut = enSecondes(morceau.debut);
    const retard = Math.max(0, contexte.currentTime - debut); // déjà commencé : reprendre au bon endroit
    if (morceau.rappel) {
      source.start(debut + retard, retard);
    } else {
      source.loop = true;
      source.start(debut + retard, retard % source.buffer.duration);
      source.stop(enSecondes(morceau.fin));
    }
    audio.sources.push(source);
  }
}

// Débloquer le son au toucher : le navigateur peut le bloquer tant que personne n'a touché
// la page, par exemple après un rechargement. Le toucher qui lance un minuteur le débloque.
document.addEventListener(
  "pointerdown",
  () => {
    const contexte = contexteAudio();
    const utile = minuteurs.liste.length > 0 || navigation.panneau === "panneau-minuteur";
    if (contexte && contexte.state === "suspended" && utile) contexte.resume().catch(() => {});
  },
  { capture: true, passive: true },
);

// --- Tout ce qui montre les minuteurs, chaque seconde et à chaque changement ---

let minuterieFin = null;

function afficherMinuteurs() {
  const maintenant = maintenantServeur();
  const enCours = minuteursEnCours(maintenant);
  // L'écran jaune arrive à l'heure de fin, pas seulement au tour suivant de l'horloge.
  clearTimeout(minuterieFin);
  const prochaine = Math.min(...enCours.map((m) => m.fin)) - maintenant;
  if (prochaine < 2000) minuterieFin = setTimeout(afficherMinuteurs, prochaine + 20);
  afficherCaseMinuteur(enCours, maintenant);
  if (navigation.panneau === "panneau-minuteur") afficherPanneauMinuteur(enCours, maintenant);
  if (navigation.panneau === "panneau-quitter") afficherQuitterMinuteurs();
  afficherSonnerie(minuteursQuiSonnent(maintenant), maintenant);
  planifierSonnerie();
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") chargerMinuteurs();
});

// --- Éteindre et rallumer l'écran ------------------------------------------------------

// Le premier toucher sur l'écran noir rallume seulement. L'écran noir reste en place
// jusqu'à la fin de ce toucher (pointerup puis click) : le click tombe sur lui et pas
// sur le bouton qui est dessous. Les clics des 500 ms suivantes sont aussi ignorés.
const DELAI_SANS_CLIC_MS = 500;
const RELECTURE_DEPARTS_APRES_RALLUMAGE_MS = 1500;

let rallumageEnCours = false;
let clicsIgnoresJusqua = 0;

function montrerVeille(eteint) {
  $("veille").hidden = !eteint;
  document.body.classList.toggle("ecran-eteint", eteint);
}

async function eteindre() {
  // D-032 : la radio s'arrête quand on éteint l'écran.
  arreterRadio();
  // D-026 : l'écran éteint revient à l'accueil ; au rallumage, on voit l'accueil.
  ouvrirPage("accueil");
  montrerVeille(true);
  try {
    await fetch("/api/ecran/eteindre", { method: "POST" });
  } catch (erreur) {
    // Serveur injoignable : l'écran noir reste quand même, le rallumage réessaiera.
  }
}

async function rallumer() {
  dernierToucher = Date.now();
  try {
    await fetch("/api/ecran/allumer", { method: "POST" });
  } catch (erreur) {
    // Serveur injoignable : la page se rallume quand même.
  }
  // Le serveur relit les départs tout de suite : on les redemande juste après.
  setTimeout(chargerTransportsUneFois, RELECTURE_DEPARTS_APRES_RALLUMAGE_MS);
}

function finDuToucherDeRallumage() {
  if (!rallumageEnCours) return;
  rallumageEnCours = false;
  clicsIgnoresJusqua = Date.now() + DELAI_SANS_CLIC_MS;
  montrerVeille(false);
}

const veille = $("veille");
veille.addEventListener("pointerdown", (evenement) => {
  evenement.preventDefault();
  evenement.stopPropagation();
  if (rallumageEnCours) return;
  rallumageEnCours = true;
  rallumer();
  // Si le toucher glisse et qu'aucun click ne suit, l'écran noir part quand même.
  setTimeout(finDuToucherDeRallumage, 800);
});
veille.addEventListener("click", (evenement) => {
  evenement.preventDefault();
  evenement.stopPropagation();
  finDuToucherDeRallumage();
});
// Filet : un click qui arrive juste après le rallumage ne touche rien.
document.addEventListener(
  "click",
  (evenement) => {
    if (Date.now() < clicsIgnoresJusqua) {
      evenement.preventDefault();
      evenement.stopPropagation();
    }
  },
  true,
);

async function synchroniserEcran() {
  // Au chargement de la page : reprendre l'état du serveur (éteint ou allumé).
  try {
    const reponse = await fetch("/api/ecran", { cache: "no-store" });
    if (reponse.ok) {
      const etat = await reponse.json();
      montrerVeille(!etat.allume);
      dansApplication = etat.application === true;
    }
  } catch (erreur) {
    // Serveur injoignable : on reste allumé.
  }
}

// --- Démarrage -------------------------------------------------------------------------

// Écran tactile : pas de menu contextuel au toucher long.
document.addEventListener("contextmenu", (evenement) => evenement.preventDefault());

ajusterEchelle();
demarrerApparence();
construireClavierCourses();
construireAjout();
construirePanneauMinuteur();
contexteAudio();
chargerStations();
mettreAJourBarre();
afficherHorloge();
synchroniserEcran();
chargerMeteo();
chargerTransports();
chargerRepas();
chargerAgenda();
chargerMinuteurs();
setInterval(chargerMinuteurs, RELECTURE_MINUTEURS_MS);
// Les hauteurs du texte changent quand la police arrive.
document.fonts.ready.then(() => {
  afficherAgendaAccueil();
  ajusterPlat();
  for (const case_ of document.querySelectorAll(".barre .case")) ajusterCase(case_);
  ajusterRecap();
});
// En paysage, une graisse demandée plus tard (le titre du plat) change encore les
// hauteurs : on mesure de nouveau à chaque police arrivée.
if (PAYSAGE) {
  document.fonts.addEventListener("loadingdone", () => {
    if (navigation.page === "accueil") afficherAgendaAccueil();
    ajusterPlat();
  });
}
// Le compte à rebours avance entre deux lectures, sans nouvel appel au serveur.
setInterval(() => {
  afficherTransports();
  if (navigation.page === "tram") afficherSchema();
}, 10 * 1000);
