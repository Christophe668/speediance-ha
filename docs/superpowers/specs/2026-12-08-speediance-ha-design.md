# Intégration Home Assistant « Speediance » — Design

Date : 2026-12-08
Statut : brouillon, en attente d'approbation

## Intention

Christophe possède un **Speediance Gym Monster 3** et veut que ses données
d'entraînement vivent dans Home Assistant : les voir sur un tableau de bord,
les interroger depuis son assistant, et s'en servir comme déclencheurs et
conditions d'automatisations. Il veut **sa propre intégration** (pas réutiliser
`xLuisx01x/ha-speediance` telle quelle), maintenue par lui.

## Approches envisagées

| Approche | Compromis | Décision |
|---|---|---|
| **1. Intégration HA (custom component Python, HACS) qui interroge l'API cloud Speediance** | Pas de matériel, pas de modification de la machine. Données disponibles seulement après la fin d'une séance (pas de temps réel). API non officielle. | **Choisie par Christophe** |
| 2. Connexion locale à la machine (BLE / LAN) | Temps réel possible, mais aucun protocole documenté pour le GM3 : rétro-ingénierie longue et incertaine. Les projets « Bluetooth » existants ne parlent pas à la machine (ils simulent un clavier USB, ou passent par l'app Monster Remote installée sur la machine). | Écartée pour la v1 |
| 3. Passerelle externe (CLI Go / service MQTT) | Un service de plus à héberger et maintenir, sans gain par rapport à 1. | Écartée |

## Objectifs (v1)

- Configuration entièrement par l'UI (config flow) : email, mot de passe, région.
- Unité : l'API renvoie les poids dans l'unité d'affichage du compte, sans
  conversion. L'option kg/lb **étiquette** les valeurs, elle ne convertit pas
  (à confirmer à l'étape 0).
- Un appareil HA « Gym Monster » avec des capteurs utiles aux automatisations et au tableau de bord.
- Un événement HA à chaque nouvelle séance détectée.
- Des actions (services) de lecture pour obtenir le détail des séances (utilisable par Assist / LLM et scripts).
- Installable via HACS (dépôt GitHub personnel, « custom repository »).
- Fonctionne avec le **GM3** (à valider d'abord, voir « Étape 0 »).

## Non-objectifs (v1)

- Temps réel pendant la séance (rep par rep, poids en cours, repos).
- Contrôle de la machine (poids, modes).
- Écriture de programmes vers la machine (`create_program`) — candidat v2.
- Soumission à l'intégration officielle HA core.
- Support multi-compte au-delà de ce que le config flow donne naturellement.

## Anti-objectifs (échec même si « ça marche »)

- **Déconnecter Christophe de son téléphone ou de sa machine.** Ne jamais se
  connecter avec `App_type` `SOFTWARE` (téléphone) ni `HARDWARE` (machine).
- Marteler l'API (elle limite le débit ; un comportement agressif peut faire
  bloquer le compte).
- Écrire quoi que ce soit dans l'historique d'entraînement en v1.
- Stocker ou journaliser le mot de passe / le token en clair dans les logs.
- Faire exploser la base de données HA (attributs énormes enregistrés à chaque mise à jour).

## Contraintes connues sur l'API (non officielle)

Sources : `labatt/speediance-api` (docs/auth.md, docs/verified.md),
`stozo04/speediance-cli` (MIT), `xLuisx01x/ha-speediance`.

- Base : `https://api2.speediance.com/api/` (une base EU existe aussi ; la CLI
  et ha-speediance gèrent « auto : EU puis Global »).
- Réponses enveloppées `{"code": 0, "message", "data"}` ; `code` ≠ 0 = erreur.
  `90` = session prise par un autre client, `91` = expirée.
- **Une session par type de client.** Utiliser l'emplacement `NANO` (repli
  `BIKE`) avec l'en-tête `Versioncode: 1`. Ces emplacements sont libres tant
  qu'on ne possède pas ces produits.
- Connexion : `POST app/v2/login/verifyIdentity` puis `POST app/v2/login/byPass`
  → `token` + `appUserId`, envoyés en en-têtes `Token` / `App_user_id`, avec
  `Timestamp`, `Timezone`, `Utc_offset`, `Mobiledevices`, `Accept-Language`.
- Une connexion `NANO`/`BIKE` ne renvoie pas l'unité de poids fiable → l'unité
  (kg/lb) est une option de configuration.
- `Versioncode` conditionne le contenu ; ne pas le faire varier brutalement.
- **GM3 jamais testé** par aucun projet public : `device_type` et éventuels
  écarts de format inconnus.

## Étape 0 — Spike de validation GM3 (jetable)

Avant toute construction : un petit script Python autonome, lancé par
Christophe sur sa machine (identifiants en variables d'environnement, jamais
transmis), qui :

1. se connecte sur l'emplacement `NANO` ;
2. liste les séances des 14 derniers jours et le détail de la plus récente ;
3. appelle les routes de stats (charge d'entraînement, forme/fatigue, fatigue
   musculaire, score de force) ;
4. affiche un résumé anonymisé (noms de champs, types, présence de données,
   `device_type` observé).

5. vérifie l'unité des poids renvoyés (comparer une valeur connue de l'app).

Résultat attendu : confirmer quelles routes fonctionnent pour un compte GM3 et
ajuster la liste de capteurs ci-dessous. Lecture seule.

**Point d'arrêt :** le plan est en deux phases. Si la connexion `NANO`/`BIKE`
ou les routes de séances échouent pour le GM3, on s'arrête et on revient vers
Christophe avant d'écrire l'intégration. Si seules les routes de stats
échouent, la v1 se construit avec les capteurs de séances uniquement.

## Design de l'intégration

### Structure

Domaine `speediance`, dépôt `speediance-ha` :

```
custom_components/speediance/
  __init__.py        # setup/unload de l'entrée, enregistrement des services
  manifest.json      # iot_class: cloud_polling, config_flow: true
  config_flow.py     # identifiants + région + unité ; reauth ; options
  api.py             # client HTTP async (aiohttp via la session HA), sans dépendance HA
  coordinator.py     # DataUpdateCoordinator(s)
  sensor.py
  binary_sensor.py   # (si utile, voir capteurs)
  services.yaml, strings.json, translations/{en,fr}.json
  diagnostics.py     # avec masquage des données sensibles
hacs.json
tests/
```

Le client `api.py` est isolé de HA pour pouvoir être testé seul et réutilisé
par le spike.

### Authentification

- Config flow : email, mot de passe, région (Auto / EU / Global), unité (kg/lb).
- Le mot de passe est stocké dans l'entrée de configuration (pratique standard
  HA) pour pouvoir se reconnecter automatiquement.
- `code` 91 (expirée) → reconnexion immédiate.
- `code` 90 (emplacement pris par un autre client) → **une** reconnexion, puis
  si ça se reproduit : pause (pas de nouvelle connexion avant le cycle suivant),
  et après 3 occurrences consécutives, arrêt des reconnexions + *repair issue*
  HA expliquant le conflit d'emplacement. Jamais de boucle de connexion.
- L'emplacement (`NANO` par défaut, `BIKE` au choix) est une option.
- Si la reconnexion échoue (mauvais mot de passe) → flux **reauth** HA.
- `unique_id` de l'entrée = `appUserId`.

### Rafraîchissement

- Coordinateur « séances » : toutes les **15 min** par défaut (option
  configurable, minimum 5 min).
- Coordinateur « santé/stats » : toutes les **heures** (ces données bougent peu).
- Erreurs réseau / throttling → `UpdateFailed`, backoff naturel du coordinateur.

### Entités (appareil « Gym Monster 3 »)

Capteurs v1 (sous réserve de l'étape 0) :

| Entité | Valeur | Notes |
|---|---|---|
| Dernière séance | titre | attributs : date, durée, volume, calories, training_id |
| Dernière séance – horodatage | timestamp | `device_class: timestamp` |
| Jours depuis la dernière séance | entier | pour rappels |
| Séances cette semaine | entier | semaine ISO (lundi) |
| Volume 7 jours | kg/lb | `state_class: measurement` |
| Temps d'entraînement 7 jours | min | |
| Calories 7 jours | kcal | |
| Charge d'entraînement (aujourd'hui) | TRIMP | + attributs min/max recommandés |
| Forme / statut d'entraînement | score 0–100 | attributs fitness / fatigue / statut |
| Score de force | entier | attributs par région |
| Fatigue musculaire | groupe le plus fatigué | attributs par groupe |

Choix de stockage : les longues listes (historique des séances) ne sont **pas**
mises en attributs d'état enregistrés ; elles sont accessibles via les services.

### Événement

`speediance_workout_completed` déclenché une fois par nouvelle séance détectée
(comparaison avec le dernier `training_id` connu, persisté pour ne pas
re-déclencher au redémarrage). À la première installation : aucun événement
(on mémorise seulement la dernière séance). Plusieurs nouvelles séances entre
deux interrogations : un événement par séance, dans l'ordre chronologique. Données : id, titre, début, durée, volume,
calories.

### Services (lecture seule, avec réponse)

- `speediance.get_workouts` (jours, `details: bool`)
- `speediance.get_workout` (training_id)

### Livrables autour du code

- README (FR/EN) : installation HACS, avertissement « API non officielle »,
  explication des emplacements de session.
- Exemple de tableau de bord + 2 automatisations d'exemple (rappel après N jours
  sans séance ; notification de résumé à la fin d'une séance), créées dans
  l'instance HA de Christophe via le connecteur Home Assistant après accord.

## Laissé au constructeur

- Noms exacts des routes de liste/détail des séances (reprendre ceux de
  speediance-cli / ha-speediance, confirmés par l'étape 0).
- Version Python / HA minimale (suivre la version HA actuelle de Christophe).
- Organisation des tests (pytest-homeassistant-custom-component recommandé).
- Libellés et icônes.

## Décisions prises par Claude (à vérifier)

- Emplacement de session `NANO` par défaut (option `BIKE`) — à confirmer :
  Christophe ne possède ni Nano ni Bike sur ce compte.
- Gestion de `code` 90 : une reconnexion, puis pause, puis repair issue.
- Événement : rien au premier setup, un par séance nouvelle.
- Intervalles 15 min / 1 h.
- Écriture de programmes repoussée en v2.
- Licence MIT (le code s'inspire de projets MIT).
