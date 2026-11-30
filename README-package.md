# desk — le bureau distant Windows, en package Nivuus

Ce répertoire est un **package Nivuus** (`nivuus.dev/v1`) : le moteur
d'installation le découvre, l'offre dans l'assistant, et l'installe par les
trois mêmes phases que n'importe quel package tiers. Il n'a rien de
spécial — c'est le point : si l'API ne suffisait pas pour lui, elle ne
suffirait pour personne.

| Phase | Ce qu'elle fait |
|---|---|
| `resolve` | Lecture seule, et **avant `partition()`** — le disque cible n'existe pas encore. Dérive l'adresse d'écoute, le port, les deux adresses TURN et le proxy de confiance ; valide `node` contre `engines.node` ; **refuse**, avec une raison, ce qui ne peut pas être dérivé. Émet un événement `refuse` et sort en code 0 — jamais une exception non rattrapée (voir `hooks/resolve.py`). ⚠️ Il ne dérive **aucune origine CORS** : `PLATEFORME_ORIGINE_CLIENT` n'est écrite par aucun hook, son absence étant le cas nominal derrière un proxy. Cette ligne l'affirmait ; c'était faux, relevé par la revue finale de branche. |
| `install` | **Un pré-vol d'abord** : ce qui manque à la source (`client/dist`, `plateforme/node_modules/.bin/tsx`, `proto/ts/`, un runtime Node à déposer) est dit **avant qu'un secret soit tiré**. Pose ensuite la plateforme, le client bâti et `proto/ts/` sous `/opt/nivuus/desk/`, **le runtime Node sous `/opt/nivuus/node/`**, pris sur le `node` de la machine qui joue le hook ou, s'il n'y en a aucun sur le PATH (le cas d'un rejeu par `nivuus update` : la cible n'a que le runtime déjà déposé), repris tel quel depuis `/opt/nivuus/node/` sans se recopier sur lui-même, l'unité systemd `desk-plateforme.service`, `desk.env` (secrets tirés au sort, jamais demandés au wizard), `turnserver.conf`. N'a **aucun** canal `refuse` : une erreur ici sort en code non nul, avec une phrase (voir `hooks/install.py`). |
| `activate` | **Ne contacte jamais la VM Windows** (depuis le 30 novembre 2026, voir « Ce que `desk` exige dans l'invité » plus bas). Refuse d'abord `vb_audio`, arme le lien systemd que `install` n'a fait que poser, redémarre le service, crée le compte administrateur initial, enrôle l'agent, **lui attribue la VM** (`hooks/administration.py`), et **compile `agent.exe` par compilation croisée et le publie dans l'arbre de `desk`** (`/opt/nivuus/desk/agent/`, avec son manifeste ; `scripts/build-agent-croise.sh`, `hooks/agent_payload.py`). |

**Dépendance dure** : `desk` ne peut pas s'installer sans `console`
(`nivuus-package.yaml::requires.packages`) — c'est `console` qui provisionne
la VM Windows, y déploie l'agent et l'arme en session 1. Sans elle, `desk`
installerait un service qui n'a rien à piloter.

🔴 **C'est cette dépendance, et elle seule, qui garantit la VM — jamais un
contrôle de `resolve`.** Le moteur refuse un pré-requis manquant
(`missing_dependencies`) **avant** le premier hook `resolve` et **avant**
`partition()`. `resolve` a porté, jusqu'au 30 août 2026, une porte
`hw["vm_windows"]` : une clé qu'aucun producteur du moteur ne pose
(`common/hardware.py::detect_all()` en rend huit), éprouvée à une phase où la
VM ne peut pas encore exister. Elle refusait donc toujours, et le moteur
traduit un refus en arrêt de l'installation **entière**. La porte a vécu
ensuite dans `activate` (un échange WinRM réel), puis en a été retirée le
30 novembre 2026 : voir la section suivante ;
`tests/test_desk_contrat_hw.py` fige le contrat de `hw` en lisant les clés du
**producteur** au lieu de les inventer.

## Ce que `desk` exige dans l'invité : déclaré ici, appliqué par `console`

L'agent a besoin, dans l'invité Windows, de ce que Windows n'active pas par
défaut : son pont fichiers (`agent/src/pont.rs`) tourne sur ProjFS
(fonctionnalité facultative `Client-ProjFS`). `activate` l'activait lui-même
par le chemin WinRM de `console`, et **sortait en 1 quand l'invité ne répondait
pas** — donc `nivuus update desk` échouait presque toujours, l'invité étant
hiberné la plupart du temps (`vm-idle-shutdown` de `console`), alors que le
redémarrage de la plateforme et la publication d'`agent.exe` avaient réussi
(relevé le 30 novembre 2026).

L'invité, son cycle d'alimentation et son accès WinRM appartiennent à
`console`, qui livre déjà l'agent dans un invité existant à son réveil
(`console/guest/agent_sync.py`). `desk` **déclare** donc ce qu'il exige dans
`guest-requirements.json`, à la racine du package — que le moteur copie avec
le reste de l'arbre sous `/opt/nivuus-packages/desk/` — et `console` l'applique
chaque fois que l'invité tourne (`console/guest/guest_requirements.py`,
`nivuus-guest-requirements.timer`, journal :
`journalctl -u nivuus-guest-requirements.service`). Un redémarrage de l'invité
reste nécessaire pour qu'une fonctionnalité fraîchement activée prenne effet ;
`console` le dit dans son journal et ne le prend jamais (une sortie
d'hibernation n'en est pas un). Le format est un contrat entre les deux dépôts :
`tests/fixtures/guest-requirements-contract.json`, identique des deux côtés et
épinglé par son sha256 (`tests/test_desk_guest_requirements.py`).

🔴 **ET DEPUIS LE 30 AOÛT 2026, LA CHAÎNE ENTIÈRE EST JOUÉE PAR L'API DU
MOTEUR** — `tests/test_desk_moteur_reel.py`. Le garde ci-dessus est
STATIQUE (il lit les clés du producteur par `ast`) ; celui-ci les FAIT
COURIR : `hw` vient de `detect_all()`, le manifeste de `load_manifest`, les
réponses de `validate_answers`, et les trois hooks sont lancés par
`packages/runner.py` (`run_resolve`, `run_install`, puis la phase `activate`
avec la fusion réelle `merge_into_hw`). ⚠️ **Il n'appelle NI `run.py`, NI
`plan_packages()`, NI `apply_packages()`** : le premier partitionne
(`run.py:82`), le dernier fait un `apt-get` en chroot. Et il n'appelle pas
`run_activate` telle quelle — cette fonction ne passe **aucun `--root`**,
donc le hook travaillerait sur le `/` de la machine de test ; la suite passe
par `_run_hook(..., root=<racine temporaire>)` et éprouve ce contrat par
`inspect.signature` plutôt que de le supposer. Voir son docstring, qui porte
la ROUGE mesurée sur la porte réinsérée et la preuve que la suite d'hier
restait VERTE dessus.

## Le wizard

Quatre questions, et pas une de plus — le reste est **dérivé** (les deux
adresses TURN, le port) ou **tiré au sort** (le secret de jeton) :

| Clé | Type | Ce qu'elle pilote |
|---|---|---|
| `admin_email` | texte | le courriel du premier compte |
| `admin_password` | secret | son mot de passe |
| `auth_mode` | choix (`motdepasse` / `pomerium`) | comment les utilisateurs s'authentifient — un **mode**, jamais un armement : une valeur inconnue lève côté service |
| `vb_audio` | bool, défaut `false` | poser VB-Audio dans la VM (licence **personnelle seulement** — une option que l'opérateur arme, jamais un défaut). ⚠️ **Refusée par `resolve` puis par `activate` tant qu'aucune charge utile VB-Audio n'existe** : rien ne la livre dans l'invité aujourd'hui |

## `agent.exe` ne s'invente plus : il se recompile

`console/guest/fetch_payload.py` déclarait l'agent « extrait de la VM avant
son effacement » et « jamais récupérable autrement » — un binaire que
personne ne savait refabriquer. `scripts/build-agent-croise.sh` le
refabrique par compilation croisée (`x86_64-pc-windows-gnu`, sans la VM),
et `activate` le **publie dans l'arbre de `desk`**, jamais dans celui d'un
autre package :

```
/opt/nivuus/desk/agent/agent.exe
/opt/nivuus/desk/agent/agent.manifest.json   {"schema": 1, "file": "agent.exe", "sha256": …, "size": …, "desk_version": …}
```

**`desk` est le seul propriétaire d'`agent.exe`** (décision du 16 novembre
2026). Il le déposait auparavant dans
`<NIVUUS_PACKAGES_DIR>/console/guest/payload/agent/`, un répertoire que
`nivuus update console` remplace en entier : l'agent revenait alors à la copie
suivie par `console`, et rien ne rejouait cette activation. `console` ne suit
plus aucun binaire ; il lit cette publication au moment où il prépare la
charge utile d'un invité, vérifie le binaire contre le manifeste, et refuse
tout le reste (`console/desk_agent.py`, dépôt `nivuus/installer`).

Ce qu'un lecteur peut observer est soit **aucun manifeste** (rien n'est
publié), soit **un manifeste et, à côté, le binaire complet qu'il décrit** :
la compilation tombe dans un répertoire de travail, l'ancien manifeste est
retiré, le binaire est renommé en place, et le nouveau manifeste est écrit en
dernier (fichier temporaire puis renommage). Une compilation identique à ce
qui est déjà publié ne réécrit rien.

La publication ne dépend pas de la VM : `console` construit cette VM à partir
d'une charge utile qui a besoin de cet agent, et le moteur n'ordonne pas les
activations de deux packages entre elles.
⚠️ Au tout premier démarrage, `console` peut atteindre son étape `payload`
avant que cette publication existe : il s'arrête alors en le disant et
reprend au démarrage suivant. Fermer cet écart demande de publier depuis
`install` (qui, lui, est ordonné par `requires.packages`), donc de livrer un
`agent.exe` déjà compilé dans la release — ce qui n'existe pas encore.

Le chemin et le format sont un contrat entre deux dépôts :
`tests/fixtures/agent-publication-contract.json` est le même fichier des deux
côtés, épinglé par son sha256 dans `tests/test_desk_agent_contract.py` ici et
dans `console/tests/test_console_desk_agent.py` là-bas.

⚠️ **Ce que ce dépôt n'établit pas** : que le binaire produit par
compilation croisée FONCTIONNE. Il se lie ; c'est un produit `mingw` là où
l'ancien était bâti sur la VM en MSVC, et il n'a jamais tourné. Le juge est
une exécution sur la VM — voir la spec du chantier `package-nivuus`, § 4.3.

## 🔴 Ce que `make test` éprouve, et ce qu'il n'éprouve PAS

**Les suites de `tests/` ne remplacent `scripts/verify-all.sh` sous aucun
prétexte — elles n'éprouvent pas la même chose, et les confondre ferait
croire qu'un `make test` vert vaut recette du produit.**

| | Ce qu'il éprouve | Ce qu'il ne touche jamais |
|---|---|---|
| `make test` (ce package) | le **packaging** : le manifeste et le wizard (`nivuus-package.yaml`, `wizard.yaml`), les trois hooks (`resolve`/`install`/`activate`), le contrat de `hw` avec le moteur voisin, et le script de compilation croisée qui dépose `agent.exe` | l'agent Rust réel, la plateforme, le client, le protocole partagé — aucun d'eux ne tourne ici |
| `env -u TURN_URL -u TURN_SECRET ./scripts/verify-all.sh` | le **produit** : `cargo test`/`cargo clippy` du workspace agent+proto, les suites et le typecheck du client, `design:verifier` (les huit contrôles de token/contraste/poids CSS), les suites et le typecheck de `proto/ts/`, les suites et le typecheck de la plateforme (SQLite et Postgres) | le packaging — aucune de ses dix étapes ne lit `nivuus-package.yaml`, un hook ou un wizard |

🔴 **`make test` N'EST PAS HERMÉTIQUE, ET CETTE PAGE A AFFIRMÉ LE CONTRAIRE.**
Elle disait « contre un moteur et un système de fichiers **factices** » ;
c'est faux, relevé par la revue finale de branche. Les installations 1, 2, 3
et 7 de `tests/test_desk_install.py` lisent le **vrai dépôt** (elles ne
posent pas `DESK_SOURCE_RACINE`) et copient le vrai
`plateforme/node_modules` et le vrai `client/dist` ; l'installation 7 dépose
le **vrai runtime Node** de cette machine. ⚠️ **L'installation 5 EST
HERMÉTIQUE, à la différence des quatre autres** : elle pose
`DESK_SOURCE_RACINE` vers une source minimale FACTICE
(`tests/desk_install_fixtures.py::poser_source_minimale`), pour rejouer
`install` deux fois de suite sans dépendre du vrai dépôt — corrigé ici après
que la revue finale suivante l'a relevé (le fond ne change pas : quatre
scénarios sur cinq lisent le vrai dépôt, et cela suffit à rendre `make test`
non hermétique). `tests/test_desk_manifeste.py` et
`tests/test_desk_contrat_hw.py` lisent le **vrai dépôt voisin**
`../installer`. ⚠️ **`tests/test_desk_moteur_reel.py` fait les DEUX** : il
importe le moteur voisin ET joue un `install` réel sous `$TMPDIR` — environ
**215 Mio copiés** par exécution (le runtime Node 124 Mio, `npm` 20 Mio,
`plateforme/` 70 Mio). Poser `TMPDIR=/var/tmp` si `/tmp` est un tmpfs
étroit. Sur un clone frais, `make test` échoue. Ce qu'il exige :

```bash
cd plateforme && npm install     # node_modules/.bin/tsx
cd client && npm run build       # client/dist
# un node conforme a engines.node de plateforme/package.json dans le PATH
# le depot voisin installer/ a cote de desk/ (ou DESK_INSTALLER_RACINE)
```

Un `make test` vert ne dit donc **rien** de l'agent, de la plateforme, du
client ou du protocole ; un `verify-all.sh` vert ne dit **rien** du
manifeste, des hooks ou du dépôt d'`agent.exe`. Les deux sont nécessaires,
aucun ne couvre l'autre.

### La règle de découverte de `make test`

`make test` **découvre** les suites, il ne les énumère pas à la main : toute
suite de `tests/` porte le préfixe `test_`, et rien d'autre dans ce
répertoire ne le porte. `tests/desk_activate_fixtures.py` et
`tests/desk_install_fixtures.py` — les deux modules de fixtures partagées —
s'appellent délibérément SANS ce préfixe précisément pour ne pas être
découverts : ce ne sont pas des suites, les exécuter directement ne fait rien
d'utile (voir leurs propres en-têtes). Une suite ajoutée demain n'a donc rien à câbler
dans le `Makefile` : il suffit qu'elle s'appelle `test_desk_*.py`.

## Commandes

```bash
make test      # les suites de packaging de ce package (voir ci-dessus)
make help      # liste les cibles
```

Pour recetter le produit — jamais remplacé par ce qui précède :

```bash
env -u TURN_URL -u TURN_SECRET ./scripts/verify-all.sh
```

Voir `docs/claude/commands.md` pour tout le reste de l'outillage : la VM
Windows, `scripts/build-agent.sh`, les recettes navigateur.
