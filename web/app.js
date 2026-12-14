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

// Ligne d'état du trafic (D-033) : "Trafic normal" ou le titre de la perturbation.
function afficherTrafic(trafic) {
  const ligne = $("transports-trafic");
  ligne.classList.toggle("perturbe", Boolean(trafic && !trafic.normal));
  if (!trafic) {
    ligne.textContent = "";
  } else if (trafic.normal) {
    ligne.textContent = "Trafic normal";
  } else {
    const autres = trafic.titres.length - 1;
    ligne.textContent = `Perturbation : ${trafic.titres[0]}${autres > 0 ? ` (+${autres})` : ""}`;
  }
}

function afficherTransports() {
  const zone = $("transports-arrets");
  const donnees = dernierTransports;
  if (!donnees) return;
  const maintenant = Date.now();
  if (!$("vue-transports").hidden) afficherDetailTransports(maintenant);

  $("transports").dataset.etat = donnees.etat;
  $("transports-etat").textContent = donnees.message;
  afficherTrafic(donnees.trafic);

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

const NB_DEPARTS_DETAIL = 5; // D-036 : les 5 prochains départs par sens
const RELECTURE_SCHEMA_MS = 30 * 1000;

function afficherMessagesTram(donnees) {
  const messages = donnees.arrets.flatMap((arret) => arret.messages || []);
  const zone = $("detail-messages");
  if (messages.length === 0) {
    zone.replaceChildren(element("p", "trafic-normal", "Trafic normal."));
    return;
  }
  zone.replaceChildren(
    ...messages.map((message) => {
      const bloc = element("section", "message-trafic");
      bloc.append(element("h3", null, message.titre));
      if (message.texte) bloc.append(element("p", null, message.texte));
      return bloc;
    }),
  );
}

// Schéma de la ligne : les arrêts en colonne, les trams qui arrivent entre deux arrêts.
function afficherSchema(parcours) {
  const zone = $("detail-schema");
  if (!parcours || parcours.lignes.length === 0) {
    zone.replaceChildren();
    return;
  }
  const maintenant = Date.now();
  zone.replaceChildren(
    ...parcours.lignes.map((ligne) => {
      const bloc = element("section", "schema");
      bloc.append(element("h3", "vue-titre", `Ligne ${ligne.ligne} : où sont les trams`));
      const liste = element("ol", "schema-arrets");
      ligne.arrets.forEach((nom, rang) => {
        const arret = element("li", rang === ligne.ici ? "schema-arret ici" : "schema-arret", nom);
        liste.append(arret);
        // Prochain tram d'un sens encore à son terminus : son heure de départ, sans position.
        for (const attente of (ligne.attentes || []).filter((a) => a.rang === rang)) {
          const heure = formatHeure.format(new Date(attente.heure));
          liste.append(element("li", "schema-attente", `Prochain départ de ${attente.terminus} : ${heure}`));
        }
        for (const tram of ligne.trams.filter((t) => t.entre[0] === rang)) {
          const fleche = tram.monte ? "↑" : "↓";
          const dans = texteDans({ heure: tram.heure }, maintenant);
          liste.append(element("li", "schema-tram", `${fleche} Tram vers ${tram.destination} · ici dans ${dans}`));
        }
      });
      bloc.append(liste);
      if (ligne.trams.length === 0) {
        bloc.append(element("p", "vide", "Aucun tram en route vers l'arrêt avec un suivi en temps réel."));
      }
      return bloc;
    }),
    element("p", "legende", "Position estimée d'après l'heure réelle de passage aux arrêts."),
  );
}

let minuterieSchema = null;

async function chargerSchema() {
  clearTimeout(minuterieSchema); // une seule relecture en attente, même si la vue est rouverte
  if ($("vue-transports").hidden) return;
  try {
    const reponse = await fetch("/api/tram", { cache: "no-store" });
    if (reponse.ok) afficherSchema(await reponse.json());
  } catch (erreur) {
    // Le schéma garde son dernier état ; nouvel essai dans 30 secondes.
  }
  minuterieSchema = setTimeout(chargerSchema, RELECTURE_SCHEMA_MS);
}

function afficherDetailTransports(maintenant) {
  const donnees = dernierTransports;
  if (!donnees) return;
  $("detail-transports-etat").textContent = donnees.message;
  afficherMessagesTram(donnees);
  $("detail-transports").replaceChildren(
    ...donnees.arrets.map((arret) => {
      const bloc = element("section", "detail-arret");
      bloc.append(element("h3", "vue-titre", arret.nom));
      for (const sens of arret.sens) {
        const departs = sens.departs
          .filter((depart) => Date.parse(depart.heure) >= maintenant - DEPART_PASSE_MS)
          .slice(0, NB_DEPARTS_DETAIL);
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
  afficherSchema(null);
  ouvrirVue("vue-transports");
  chargerSchema();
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

// --- Agenda du jour --------------------------------------------------------------------

const RELECTURE_AGENDA_MS = 60 * 1000;

let dernierAgenda = null;

// Une ligne d'événement. Un toucher ouvre son détail (heure de fin, lieu, description).
function ligneEvenement(evenement) {
  const ligne = element("li", evenement.termine ? "evenement termine" : "evenement");
  ligne.append(
    element("span", "evenement-heure", evenement.heure),
    element("span", "evenement-titre", evenement.titre),
  );
  ligne.addEventListener("click", (clic) => {
    clic.stopPropagation(); // le bloc lui-même ouvre la vue "À venir"
    ouvrirEvenement(evenement);
  });
  return ligne;
}

function ouvrirEvenement(evenement) {
  $("evenement-titre").textContent = evenement.titre;
  $("evenement-quand").textContent = evenement.quand;
  $("evenement-lieu").textContent = evenement.lieu;
  $("evenement-lieu-zone").hidden = !evenement.lieu;
  $("evenement-description").textContent = evenement.description;
  $("evenement-description-zone").hidden = !evenement.description;
  ouvrirVue("vue-evenement");
}

function afficherAVenir() {
  const agenda = dernierAgenda;
  if (!agenda) return;
  $("a-venir-etat").textContent = agenda.message;
  const zone = $("a-venir-jours");
  if (agenda.a_venir.length === 0) {
    zone.replaceChildren(element("p", "vide", "Rien de prévu dans les 7 prochains jours."));
    return;
  }
  zone.replaceChildren(
    ...agenda.a_venir.map((jour) => {
      const bloc = element("section", "a-venir-jour");
      const liste = element("ul", "agenda-liste");
      liste.append(...jour.evenements.map(ligneEvenement));
      bloc.append(element("h3", "vue-titre", jour.jour), liste);
      return bloc;
    }),
  );
}

function afficherAgenda(agenda) {
  dernierAgenda = agenda;
  $("agenda").dataset.etat = agenda.etat;
  $("agenda-etat").textContent = agenda.message;
  if (!$("vue-a-venir").hidden) afficherAVenir();
  const liste = $("agenda-liste");
  if (agenda.evenements.length === 0) {
    const vide = agenda.etat === "ok" ? "Rien de prévu aujourd'hui." : "";
    liste.replaceChildren(...(vide ? [element("li", "vide", vide)] : []));
    return;
  }
  liste.replaceChildren(...agenda.evenements.map(ligneEvenement));
}

// --- Vue "Mois" : tout l'agenda, passé et avenir, un mois à la fois -------------------

const JOURS_COURTS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

let moisAffiche = null; // { annee, mois } avec mois de 1 à 12
let jourChoisi = null; // "2027-04-04"
let dernierMois = null;
let numeroDeDemande = 0;

function moisDAujourdhui() {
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
  for (const case_ of $("mois-grille").querySelectorAll(".mois-jour")) {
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
      ? jour.evenements.map(ligneEvenement)
      : [element("li", "vide", "Rien de prévu ce jour-là.")]),
  );
}

function afficherMois(donnees) {
  dernierMois = donnees;
  $("mois-titre").textContent = donnees.titre;
  $("mois-etat").textContent = donnees.message;
  const grille = $("mois-grille");
  const cases = JOURS_COURTS.map((nom) => element("li", "mois-entete", nom));
  for (let i = 0; i < donnees.decalage; i += 1) cases.push(element("li", "mois-vide"));
  for (const jour of donnees.jours) {
    const case_ = element("li", "mois-jour");
    case_.dataset.date = jour.date;
    if (jour.aujourdhui) case_.classList.add("aujourdhui");
    case_.append(element("span", "mois-numero", String(jour.numero)));
    const nombre = jour.evenements.length;
    if (nombre > 0) case_.append(element("span", "mois-nombre", nombre === 1 ? "1 évén." : `${nombre} évén.`));
    case_.addEventListener("click", () => {
      jourChoisi = jour.date;
      afficherJourChoisi();
    });
    cases.push(case_);
  }
  grille.replaceChildren(...cases);
  afficherJourChoisi();
}

async function chargerMois(mois, jour) {
  moisAffiche = mois;
  jourChoisi = jour;
  const demande = (numeroDeDemande += 1);
  $("mois-titre").textContent = cleDuMois(mois);
  $("mois-etat").textContent = "Chargement du mois…";
  try {
    const reponse = await fetch(`/api/agenda/mois?mois=${cleDuMois(mois)}`, { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const donnees = await reponse.json();
    if (demande !== numeroDeDemande) return; // un autre mois a été demandé entre-temps
    afficherMois(donnees);
  } catch (erreur) {
    if (demande !== numeroDeDemande) return;
    $("mois-etat").textContent = "Serveur local injoignable.";
  }
}

function ouvrirMoisCourant() {
  const { annee, mois, jour } = moisDAujourdhui();
  const date = `${cleDuMois({ annee, mois })}-${String(jour).padStart(2, "0")}`;
  chargerMois({ annee, mois }, date);
}

$("bouton-mois").addEventListener("click", () => {
  ouvrirMoisCourant();
  ouvrirVue("vue-mois");
});
$("mois-precedent").addEventListener("click", () => decalerMois(-1));
$("mois-suivant").addEventListener("click", () => decalerMois(1));
$("mois-aujourdhui").addEventListener("click", ouvrirMoisCourant);

$("agenda").addEventListener("click", () => {
  if (!dernierAgenda || !["ok", "ancienne"].includes(dernierAgenda.etat)) return;
  afficherAVenir();
  ouvrirVue("vue-a-venir");
});

async function chargerAgenda() {
  let attente = RELECTURE_AGENDA_MS;
  try {
    const reponse = await fetch("/api/agenda", { cache: "no-store" });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const agenda = await reponse.json();
    afficherAgenda(agenda);
    if (agenda.etat === "attente") attente = RELECTURE_DEMARRAGE_MS;
  } catch (erreur) {
    $("agenda").dataset.etat = "indisponible";
    $("agenda-etat").textContent = "Serveur local injoignable.";
    attente = RELECTURE_APRES_ERREUR_MS;
  }
  setTimeout(chargerAgenda, attente);
}

// --- Radio en direct (D-032) ----------------------------------------------------------

// Le son continue quand la page revient seule à l'accueil (D-020) : la balise audio
// est hors des vues. Il s'arrête quand on éteint l'écran (voir eteindre()).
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
  $("radio-etat").textContent = texte;
  for (const bouton of $("radio-stations").querySelectorAll("button")) {
    bouton.classList.toggle("en-ecoute", radio.station !== null && bouton.dataset.id === radio.station.identifiant);
  }
  $("bouton-radio").textContent = radio.station ? `Radio : ${radio.station.nom}` : "Radio";
  $("radio-volume").textContent = `Volume ${Math.round(son().volume * 100)} %`;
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
  afficherRadio("Arrêtée.");
}

function changerVolume(ecart) {
  const audio = son();
  audio.volume = Math.min(1, Math.max(0, Math.round((audio.volume + ecart) * 10) / 10));
  try {
    localStorage.setItem("volume-radio", String(audio.volume));
  } catch (erreur) {
    // Sans stockage local, le volume revient à 50 % au prochain chargement.
  }
  afficherRadio($("radio-etat").textContent);
}

son().addEventListener("playing", () => {
  if (radio.station) afficherRadio(`En écoute : ${radio.station.nom}`);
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
      const bouton = element("button", "radio-station", station.nom);
      bouton.type = "button";
      bouton.dataset.id = station.identifiant;
      bouton.addEventListener("click", () => lireStation(station));
      return bouton;
    }),
  );
  afficherRadio($("radio-etat").textContent);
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

$("radio-arreter").addEventListener("click", arreterRadio);
$("radio-moins").addEventListener("click", () => changerVolume(-PAS_DE_VOLUME));
$("radio-plus").addEventListener("click", () => changerVolume(PAS_DE_VOLUME));
$("bouton-radio").addEventListener("click", (evenement) => {
  evenement.stopPropagation();
  ouvrirVue("vue-radio");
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
  // D-020 : l'écran éteint revient à l'accueil ; au rallumage, on voit l'accueil.
  while (pileDesVues.length > 0) fermerVue();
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

$("bouton-eteindre").addEventListener("click", (evenement) => {
  evenement.stopPropagation();
  eteindre();
});

async function synchroniserEcran() {
  // Au chargement de la page : reprendre l'état du serveur (éteint ou allumé).
  try {
    const reponse = await fetch("/api/ecran", { cache: "no-store" });
    if (reponse.ok) montrerVeille(!(await reponse.json()).allume);
  } catch (erreur) {
    // Serveur injoignable : on reste allumé.
  }
}

// --- Courses : ajouter un article à la prochaine liste ---------------------------------

// Petit clavier de secours, au cas où le clavier virtuel du Pi ne s'ouvre pas.
const TOUCHES = [
  ["a", "z", "e", "r", "t", "y", "u", "i", "o", "p"],
  ["q", "s", "d", "f", "g", "h", "j", "k", "l", "m"],
  ["w", "x", "c", "v", "b", "n", "'", "-", "é", "è"],
  ["à", "ç", "ù", "ê", "æ", "ø", "å", "1", "2", "3"],
];

let envoiEnCours = false;

function afficherCourses(courses) {
  $("courses-etat").textContent = courses.message;
  const liste = $("courses-liste");
  if (courses.articles.length === 0) {
    liste.replaceChildren(element("li", "vide", courses.etat === "ok" ? "La liste est vide." : ""));
    return;
  }
  liste.replaceChildren(
    ...courses.articles.map((article) => {
      const ligne = element("li", "courses-article");
      const retirer = element("button", "bouton-lien", "Retirer");
      retirer.type = "button";
      retirer.addEventListener("click", () => envoyerCourses("retirer", { texte: article.texte, date: article.date }));
      ligne.append(
        element("span", "courses-texte", article.texte),
        element("span", "courses-date", article.date ? `ajouté le ${article.date}` : ""),
        retirer,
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
    $("courses-etat").textContent = "Serveur local injoignable.";
  }
}

async function envoyerCourses(action, donnees) {
  if (envoiEnCours) return;
  envoiEnCours = true;
  $("courses-ajouter").disabled = true;
  $("courses-annonce").textContent = action === "ajouter" ? "Ajout en cours…" : "Retrait en cours…";
  try {
    const reponse = await fetch(`/api/courses/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(donnees),
    });
    if (!reponse.ok) throw new Error(`HTTP ${reponse.status}`);
    const resultat = await reponse.json();
    $("courses-annonce").textContent = resultat.annonce || "";
    $("courses-annonce").classList.toggle("erreur", !resultat.ok);
    afficherCourses(resultat);
    // L'article tapé reste dans le champ si l'ajout a échoué : on peut réessayer.
    if (action === "ajouter" && resultat.ok) $("courses-article").value = "";
  } catch (erreur) {
    $("courses-annonce").textContent = "Serveur local injoignable : rien n'a changé. Réessaie.";
    $("courses-annonce").classList.add("erreur");
  } finally {
    envoiEnCours = false;
    $("courses-ajouter").disabled = false;
  }
}

function construireClavier() {
  const clavier = $("clavier");
  const champ = $("courses-article");
  const touche = (texte, classe, action) => {
    const bouton = element("button", classe, texte);
    bouton.type = "button";
    bouton.addEventListener("click", action);
    return bouton;
  };
  for (const rangee of TOUCHES) {
    const ligne = element("div", "clavier-rangee");
    ligne.append(
      ...rangee.map((lettre) =>
        touche(lettre, "clavier-touche", () => {
          if (champ.value.length < 80) champ.value += lettre;
        }),
      ),
    );
    clavier.append(ligne);
  }
  const derniere = element("div", "clavier-rangee");
  derniere.append(
    touche("Espace", "clavier-touche clavier-espace", () => {
      if (champ.value && !champ.value.endsWith(" ")) champ.value += " ";
    }),
    touche("Effacer", "clavier-touche clavier-effacer", () => {
      champ.value = champ.value.slice(0, -1);
    }),
  );
  clavier.append(derniere);
}

$("courses-formulaire").addEventListener("submit", (evenement) => {
  evenement.preventDefault();
  envoyerCourses("ajouter", { article: $("courses-article").value });
});

$("bouton-courses").addEventListener("click", (evenement) => {
  evenement.stopPropagation();
  $("courses-annonce").textContent = "";
  $("courses-annonce").classList.remove("erreur");
  ouvrirVue("vue-courses");
  chargerCourses();
});

construireClavier();
chargerStations();

// --- Démarrage -------------------------------------------------------------------------

// Écran tactile : pas de menu contextuel au toucher long.
document.addEventListener("contextmenu", (evenement) => evenement.preventDefault());

afficherHorloge();
synchroniserEcran();
chargerMeteo();
chargerTransports();
chargerRepas();
chargerAgenda();
// Le compte à rebours avance entre deux lectures, sans nouvel appel au serveur.
setInterval(afficherTransports, 10 * 1000);
