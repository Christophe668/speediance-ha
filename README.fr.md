# Speediance Gym Monster pour Home Assistant

[English version](README.md)

Une intégration personnalisée Home Assistant qui lit l'historique de vos séances et vos indicateurs de santé depuis le cloud Speediance, et les expose sous forme de capteurs, de deux services en lecture seule et d'un évènement « séance terminée ». Testée avec une **Gym Monster 3**.

> **Attention : intégration non officielle.** Elle repose sur l'API de l'application mobile Speediance, obtenue par rétro-ingénierie, non documentée et non supportée par Speediance. Elle peut cesser de fonctionner à tout moment, et son usage peut être contraire aux conditions d'utilisation de Speediance. Utilisez-la uniquement avec votre propre compte, à vos risques.

## Installation

### HACS (dépôt personnalisé)

1. Dans HACS, ouvrez le menu puis **Dépôts personnalisés**.
2. Ajoutez `https://github.com/Christophe668/speediance-ha` avec la catégorie **Intégration**.
3. Installez **Speediance Gym Monster** puis redémarrez Home Assistant.

### Manuelle

Copiez `custom_components/speediance` dans le dossier `custom_components` de votre configuration Home Assistant, puis redémarrez.

Nécessite Home Assistant 2026.10.0 ou plus récent.

## Configuration

Allez dans **Paramètres > Appareils et services > Ajouter une intégration > Speediance** et renseignez :

- **E-mail et mot de passe** de votre compte Speediance. Si votre compte a été créé via Google ou Apple, définissez d'abord un mot de passe dans l'application Speediance.
- **Région** : `Auto` (essaie EU puis Global), `EU` ou `Global`.
- **Unité** : `kg` ou `lb`. C'est uniquement une étiquette : aucune conversion n'est faite. Choisissez l'unité affichée par votre application Speediance pour que les volumes correspondent.

### Emplacements de session (important)

Speediance n'autorise qu'une session active par type de client : se connecter avec un type déconnecte celui qui l'utilisait. L'intégration utilise donc par défaut l'emplacement **NANO** (ou **BIKE**), jamais **SOFTWARE** (application sur téléphone) ni **HARDWARE** (la machine), de sorte que votre téléphone et votre Gym Monster restent connectés.

Si vous possédez un Speediance Nano ou Bike qui utilise l'emplacement NANO, ouvrez les **Options** de l'intégration et choisissez `BIKE` à la place (ou l'inverse). L'enregistrement des options recharge l'intégration.

Si un autre client reprend sans cesse l'emplacement, après trois conflits consécutifs l'actualisation est suspendue et un problème de réparation **session_conflict** apparaît. Pour le résoudre : choisissez l'autre emplacement dans les options (ou déconnectez l'autre client) puis rechargez l'intégration. Le problème disparaît dès qu'une actualisation réussit.

### Fréquence d'actualisation

- Séances : toutes les 15 minutes par défaut (réglable dans les options, minimum 5). Les 35 derniers jours sont récupérés.
- Santé (charge d'entraînement, condition physique, fatigue musculaire, force) : toutes les 60 minutes.

## Entités

| Entité | Signification |
| --- | --- |
| Dernière séance | Titre de la dernière séance ; attributs : start, duration_min, volume, unit, calories, training_id |
| Heure de la dernière séance | Horodatage de la dernière séance |
| Jours depuis la dernière séance | Nombre de jours depuis la dernière séance |
| Séances cette semaine | Séances effectuées cette semaine |
| Volume 7 jours | Volume total soulevé sur 7 jours, en kg ou lb selon votre réglage |
| Durée d'entraînement 7 jours | Minutes d'entraînement sur 7 jours |
| Calories 7 jours | Calories dépensées sur 7 jours (kcal) |
| Charge d'entraînement du jour | Charge d'entraînement du jour (TRIMP) ; attributs : recommend_min, recommend_max |
| Condition physique | Score de condition physique ; attributs : fitness, fatigue, status |
| Score de force | Score de force global ; attributs : score et 1RM par zone (chest, legs, back, shoulder), weak_side, imbalance |
| Groupe musculaire le plus fatigué | Groupe musculaire le plus fatigué ; attributs : fatigue par groupe |
| Fatigue pectoraux / épaules / dos / fessiers / jambes / bras / abdos / corps entier | Un capteur par groupe musculaire renvoyé par Speediance : niveau de fatigue de 1 (faible) à 3 (élevé) ; attributs : part_id, load_status. Un groupe inconnu s'affiche « Fatigue muscle N » |

Les capteurs de santé sont indisponibles quand leurs données n'ont pas pu être récupérées. Une valeur simplement absente (par exemple pas encore de données de fatigue musculaire) s'affiche comme inconnue.

## Services

Ces services renvoient des données (utilisez « variable de réponse » dans les scripts, ou Outils de développement > Actions). `config_entry_id` est facultatif quand un seul compte est configuré.

### `speediance.get_workouts`

```yaml
action: speediance.get_workouts
data:
  days: 14        # 1 à 90, 14 par défaut
  details: true   # facultatif, false par défaut
response_variable: result
```

Renvoie `unit` et `workouts` (training_id, title, kind, start, duration_s, calories, volume, raw_type). Avec `details: true`, chaque séance reçoit aussi un objet `detail`, mais seulement pour les **10 premières** séances (une requête par séance, espacées pour ménager l'API). Au-delà, `detail` vaut `null` et la réponse contient `details_truncated: true`. Les longues séries numériques sont compactées en `{n, min, max, avg}`.

### `speediance.get_workout`

```yaml
action: speediance.get_workout
data:
  training_id: 123456
response_variable: result
```

Renvoie `unit`, `workout` et le `detail` complet d'une séance.

## Export vers openGym

Facultatif. Les séances peuvent être recopiées vers un serveur [openGym](https://github.com/DuarteSantos8/openGym) auto-hébergé, exercice par exercice et série par série.

1. Sur le serveur openGym, activez son point d'accès MCP (`COMPOSE_PROFILES=mcp` et `MCP=on` dans `.env`, puis `docker compose up -d`). Donnez au conteneur `mcp` le même `TZ` que Home Assistant, sinon les heures de début sont décalées et une séance exportée juste après sa fin peut être refusée comme « dans le futur ».
2. Dans openGym, **Réglages → Intégrations → Jetons d'API** : créez un jeton avec **Séances** sur **Modifier directement**.
3. Dans les options de l'intégration Speediance, renseignez l'adresse openGym et le jeton.

Chaque nouvelle séance détectée lors de l'actualisation est alors envoyée automatiquement. Pour en envoyer une à la main (ou la prévisualiser avec `dry_run`) :

```yaml
action: speediance.export_to_opengym
data:
  training_id: 123456   # facultatif, par défaut la dernière séance
  dry_run: true         # facultatif, aperçu sans rien enregistrer
response_variable: result
```

Conversion des séances :

- Les exercices sont cherchés par nom dans la bibliothèque d'openGym ; ceux qu'il ne connaît pas sont créés comme exercices personnels, dans le groupe musculaire indiqué par Speediance (abdos quand Speediance n'en donne pas).
- Une série avec des répétitions comptées devient des répétitions à la charge moyenne de la série (son volume divisé par ses répétitions, les deux côtés ensemble), de sorte que le volume total correspond à celui de Speediance. Les séries sans répétitions comptées (échauffements, étirements, intervalles de ski) deviennent des séries chronométrées.
- Les séances pour lesquelles Speediance ne renvoie pas de données par série (la plupart des cours, certains exercices libres) ne sont pas exportées.
- Envoyer deux fois la même séance ne crée pas de doublon. Les séances terminées pendant que Home Assistant était arrêté ne sont pas envoyées automatiquement ; utilisez l'action.

## Évènement : `speediance_workout_completed`

Déclenché pour chaque nouvelle séance détectée lors de l'actualisation (pas pour l'historique existant au premier démarrage).

| Champ | Description |
| --- | --- |
| `training_id` | Identifiant de la séance |
| `title` | Titre de la séance |
| `start` | Heure de début locale (ISO) |
| `duration_min` | Durée en minutes |
| `volume` | Volume total (dans l'unité configurée) |
| `calories` | Calories dépensées |
| `unit` | `kg` ou `lb` |

```yaml
automation:
  - alias: "Séance terminée"
    triggers:
      - trigger: event
        event_type: speediance_workout_completed
    actions:
      - action: notify.notify
        data:
          message: >-
            {{ trigger.event.data.title }} : {{ trigger.event.data.duration_min }} min,
            {{ trigger.event.data.volume }} {{ trigger.event.data.unit }},
            {{ trigger.event.data.calories }} kcal
```

## Diagnostics

Téléchargez les diagnostics depuis la page de l'intégration lorsque vous signalez un problème. L'e-mail, le mot de passe, les jetons et les identifiants utilisateur sont masqués. Ils incluent la région, l'emplacement de session, le nombre de conflits, l'état des coordinateurs, le nombre de séances et les champs de santé manquants.

## Crédits

Réalisée avec l'aide des notes d'API de [labatt/speediance-api](https://github.com/labatt/speediance-api), [stozo04/speediance-cli](https://github.com/stozo04/speediance-cli) et [xLuisx01x/ha-speediance](https://github.com/xLuisx01x/ha-speediance), tous sous licence MIT. Sans affiliation avec Speediance.

## Licence

MIT, voir [LICENSE](LICENSE).
