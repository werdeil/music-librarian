# music-librarian

[English](README.md) · **Français**

Range une bibliothèque musicale à la façon d'Apple Music, et y importe la musique déposée dans un dossier d'arrivée. Pensé pour une bibliothèque en ALAC `.m4a` avec quelques MP3, il tourne dans un seul conteneur qui surveille le dossier d'arrivée, range ce qui y arrive et enrichit les tags : ReplayGain, pochette et paroles. Il peut aussi découper les compositeurs et artistes qui regroupent plusieurs noms, sous la forme séparée par `;` que comprend Lyrion, et unifier les noms d'un même artiste écrits de plusieurs façons.

Toute commande lancée à la main est en dry-run sans `--apply`, et chaque déplacement est journalisé pour pouvoir annuler un passage. `watch`, le processus du conteneur, applique les passages qu'il lance, ceux du dashboard venant après un dry run.

## Ce qu'il fait

- **`organize`** range la bibliothèque en `Artiste de l'album/Album/NN Titre.ext` (repli sur l'artiste), `Compilations/Album/…` si le flag compilation est posé, et `D-NN Titre` pour les albums multi-disques. Les caractères qu'Apple Music remplace (`/ : ? " | ’ ´ * < > \` …) deviennent `_`. L'encodage des accents (NFC/NFD), les différences de casse seules et les noms tronqués sont tolérés, pour ne pas renommer l'existant à tort, sauf si un dossier écrit exactement comme la cible existe déjà à côté de la variante : ses fichiers le rejoignent alors. Un nouvel album rejoint de même le dossier d'une telle variante (`AURORA` se range dans `Aurora/`). Les annexes (`folder.jpg`, livrets, `.lrc`) suivent leur album, renommés `folder (2).jpg` si le nom y est déjà pris ; `.DS_Store` et `._*` sont supprimés. Un album dont les pistes ne s'accordent pas sur le flag compilation est signalé en conflit et laissé en place. Un titre ou un album ne prend qu'une valeur, sans `;` : une piste qui en tient plusieurs, ou un `;`, n'est pas rangée, si bien qu'`import` envoie son élément dans `_failed/`, et `tag` comme le tableau de bord refusent d'en écrire. Un autre champ dont les valeurs diffèrent (`Walk Off The Earth` et `Walk Off the Earth` pour artiste) est signalé `MULTIPLE`, et le passage est alors à vérifier, mais la piste est rangée d'après sa première valeur. Les fichiers `.m4a` dont l'index (atome `moov`) est placé après l'audio sont réécrits avec l'index en tête, sans réencodage, pour que Lyrion les diffuse en `alc` au lieu de les transcoder en `alcx`. `--since` ne relit que les dossiers modifiés depuis le dernier passage complet. Les règles complètes sont dans [docs/naming-rules.md](docs/naming-rules.md) (en anglais).
- **`import`** prend les dossiers d'album ou fichiers en vrac déposés dans le dossier de dépôt (FLAC, ALAC, MP3), convertit le FLAC en ALAC avec ffmpeg, un fichier par processeur à la fois (tags et pochette conservés, durée contrôlée avec ffprobe), range tout ou rien (une piste qui tient plusieurs titres garde celui qui nomme son fichier, `Voir voler un éléphant` parmi `Les Corbeaux; Voir voler un éléphant` dans `14 - Voir voler un éléphant.flac`), et n'enrichit que les dossiers cibles. Les originaux partent dans `_done/AAAA-MM-JJ/`, purgés après 7 jours ; ce qui ne peut pas être rangé part dans `_failed/`.
- **`enrich`** passe sur toute la bibliothèque et ne complète que ce qui manque ou s'écarte de la règle : genres alignés sur une liste validée (voir plus bas), ReplayGain mesuré avec ffmpeg, la pochette intégrée quand `folder.jpg` en diffère, une date complète ramenée à l'année de l'édition possédée, la seule date gardée (`--no-dates` pour les laisser : Lyrion affiche l'année d'origine d'un MP3 ou d'un FLAC qui en tient une, voir [docs/architecture.md](docs/architecture.md) (en anglais)), une valeur tenue deux fois dans un champ (`Copain de soupe; Copain de soupe`, ou un compositeur nommé deux fois) gardée une seule fois (`--no-repeats` pour les laisser), et les paroles de LRCLIB et NetEase, plus Musixmatch s'il est activé. Les paroles ne sont écrites que si le titre, l'artiste et la durée du fournisseur correspondent au fichier. Chaque piste sans paroles est recherchée à chaque passage, environ 1,5 s chacune. Une piste qu'un fournisseur déclare instrumentale reçoit `[Instrumental]` pour paroles, ce qui lui évite d'être recherchée à nouveau ; le tableau de bord en marque une à la main depuis la page de son album. Une piste dont aucun fournisseur n'a encore les paroles (une sortie récente, un bootleg, un mashup) est marquée « paroles attendues » depuis la page de son album, dans `state/lyrics-awaited.txt` : elle est toujours recherchée à chaque passage, mais quitte la liste des morceaux sans paroles à classer du tableau de bord, jusqu'à ce que son artiste, son titre, son album ou sa durée change. Une simulation ne cherche ni ne mesure rien : elle montre les changements de genres, de pochettes, de dates, de valeurs répétées et de crédits, et compte les albums à chercher sur iTunes, les pistes à mesurer et celles dont chercher les paroles, avec le temps que prendrait le passage appliqué. `--no-lyrics` laisse les paroles de côté, de loin le plus long, et `--no-genres`, `--no-replaygain` et `--no-covers` les autres outils ; un tel passage ne remplace pas celui de la semaine. Avec `--apply`, une ligne `PROGRESS` après chaque lot de 20 dossiers dit où en est chaque outil et combien de temps il lui reste, et chaque outil se termine sur un seul bilan de ses comptes et du temps qu'il a pris.
- **`scan`** lit les métadonnées de toute la bibliothèque dans un cache du dossier d'état (`metadata.db`), puis affiche le nombre de pistes par genre. Il liste d'abord la bibliothèque, puis indique tous les 1 000 fichiers lus combien il en a parcouru sur le total, et le temps restant. `organize`, `enrich`, `import`, `split` et `dedupe` lisent les tags à travers ce cache : après une lecture complète (une vingtaine de minutes pour 25 000 pistes sur disque dur), un passage n'ouvre que les fichiers dont la taille ou les dates ont changé, et un dry-run suivi de `--apply` ne lit la bibliothèque qu'une fois. Les fichiers disparus de la bibliothèque sortent du cache à chaque `scan` et à chaque passage complet d'`enrich`. `scan --force` relit tous les fichiers quel que soit le contenu du cache, comme `enrich --rescan` avant d'enrichir.
- **`split`** réécrit les tags compositeur et artiste comme `John Lennon/Paul McCartney` en `John Lennon; Paul McCartney`, le séparateur sur lequel Lyrion découpe. Une virgule ou une barre oblique ne découpe que si la bibliothèque le confirme : un crédit qui est l'artiste d'un album quelque part (`AC/DC`, `Earth, Wind & Fire`) est gardé, un crédit dont tous les morceaux sont des noms vus seuls est découpé, et tout autre attend une décision dans `state/split-decisions.txt` (`split`, `keep`, ou les noms à écrire). `split --review` les présente un par un avec une suggestion qu'Entrée accepte, peut s'arrêter et reprendre à tout moment, et saute les crédits qu'une réponse précédente règle déjà. Les artistes d'album qui ressemblent à une collaboration de noms connus (`Iggy Pop, Muse`) restent entiers, mais la passe à blanc les liste en `GUARDED` et la revue les présente en dernier, en les gardant sauf demande de découpe. L'artiste n'est réécrit que sur les pistes qui ont un artiste d'album. `import` le lance sur ce qu'il range et `enrich` sur toute la bibliothèque ; détails dans [docs/splitting.md](docs/splitting.md) (en anglais).
- **`dedupe`** repère les noms d'un même artiste écrits de plusieurs façons : identiques une fois la casse, les accents, la ponctuation et un `The` initial mis de côté (`Beyonce` / `Beyoncé`), même identifiant MusicBrainz, orthographe proche (`Mettalica`), ou nom partiel (`Bach` / `Johann Sebastian Bach`). `dedupe --review` présente chaque groupe un par un et garde les réponses dans `state/artist-aliases.txt` (`Beyonce => Beyoncé`, ou `John Lennon != Julian Lennon`), et `--apply` réécrit les variantes dans les tags. `import` et `enrich` appliquent ensuite les alias d'eux-mêmes ; détails dans [docs/dedupe.md](docs/dedupe.md) (en anglais).
- **`watch`** est le processus permanent du conteneur, qui applique chaque passage qu'il lance (`--apply` est accepté et ne change rien) : il importe ce qui arrive dans le dossier de dépôt une fois la copie terminée (et lance l'import une fois par jour, au démarrage puis à chaque nouveau jour, pour purger `_done/`), et peut lancer `organize --since` chaque nuit (`--organize-at`) et `enrich --rescan` chaque semaine (`--enrich-at "sun 03:00"`, jours en anglais ou en français) : le cache des métadonnées est ainsi relu en entier une fois par semaine, et `physical` chaque semaine (`--physical-at`).
- **`tag CHEMIN… --set CHAMP=VALEUR`** réécrit des champs de tags de pistes ou de toutes les pistes d'un dossier (titre, artiste, artiste de l'album, album, numéros et totaux de piste et de disque, nom du disque, regroupement, année, genre, compositeur, flag compilation, commentaire, identifiant de sortie Discogs ; une valeur vide efface le champ ; `replaygain=`, qui ne prend pas de valeur, efface les tags ReplayGain, mesurés de nouveau par le prochain `enrich`), puis les range là où leurs nouveaux tags les placent, changements de tags et déplacements dans un même journal. Le dry run montre les deux ; un genre prend l'orthographe de la liste validée. `tag CHEMIN… --disc-names` recopie le regroupement, le seul des deux qu'Apple Music affiche, dans le nom du disque que Lyrion affiche en tête de chaque disque, sur les albums de plusieurs disques qui ont chacun leur propre regroupement (`Jupiter` et `Mars` sur *Stadium Arcadium*), pour les pistes sans nom de disque ; les autres albums avec un regroupement sont listés comme `KEPT`.
- **`cover DOSSIER IMAGE`** fait d'une image le `folder.jpg` d'un album, convertie en JPEG avec ffmpeg si elle est dans un autre format,, l'ancien étant gardé dans le dossier d'état, puis l'intègre à ses pistes. Le dry run dit ce qu'elle remplace et dans combien de pistes elle serait intégrée ; `undo` remet l'ancien `folder.jpg`.
- **`undo JOURNAL`** rejoue le journal d'un passage à l'envers, déplacements comme changements de tags.
- **Le dashboard**, servi par `watch --listen` (sur le port 8080 avec le fichier compose), montre les passages en cours et les derniers avec leur sortie suivie en direct, la programmation, le dossier de dépôt et les questions de revue en attente de réponse, en français ou en anglais. Il ajoute aussi des dossiers ou des fichiers au dossier de dépôt depuis le navigateur, importés par `watch` comme toute copie, liste les imports en échec avec leur raison pour remettre chacun dans le dossier de dépôt ou l'écarter, lance n'importe quelle commande, d'abord en dry run, puis l'applique ou annule un passage appliqué depuis sa page, arrête un passage en cours ou retire une demande encore en file, cherche les albums ou les pistes de la bibliothèque champ par champ (un champ vide, rempli ou contenant une valeur, une année entre deux autres, les pistes sans paroles ou sans pochette intégrée…), parcourt la bibliothèque pour éditer les tags d'un album dans un formulaire, les paroles de ses morceaux comprises, chacune cherchée en ligne à la demande ou marquée attendue, son année prise parmi les éditions de l'album que MusicBrainz, Discogs ou iTunes listent à la demande, passé à `tag`, ses champs qui tiennent une valeur en double ou plusieurs valeurs marqués, et liste ces albums, supprimer le ReplayGain d'un morceau, ou remplacer la pochette de l'album par une image de n'importe quel format choisie d'un clic dessus, avec le même formulaire, et pose les questions de `split --review` et `dedupe --review`, et sur les genres que la liste validée ne connaît pas, une page à la fois, les fichiers de leurs réponses modifiables aussi en texte, à côté des morceaux sans paroles restant à classer et des albums dont les morceaux ne s'accordent pas sur un champ d'album (artiste de l'album, année, nombre de disques…) et les albums dont un morceau n'a pas d'année, ou une année qui n'est pas seule, et signale et filtre les albums physiques, et pose les questions sur les sorties Discogs seulement proches d'un album, ou d'aucun, pour la lier à son album. Servi en HTTPS, il s'installe comme une application sur un téléphone ou un ordinateur, voir [docs/web.md](docs/web.md#installing-as-an-app) (en anglais) ; détails dans [docs/web.md](docs/web.md) (en anglais).
- En option, pour une bibliothèque servie par [Lyrion Music Server](https://lyrion.org) (ex-Logitech Media Server), les lectures et notes suivent les fichiers déplacés au lieu de rester orphelines : les déplacements sont reportés dans son `persist.db`. Le plugin Alternative Play Count doit être installé, sa table étant mise à jour aussi (voir [docs/lyrion.md](docs/lyrion.md), en anglais).
- **`deezer ID|URL…`** télécharge depuis Deezer des albums (par leur identifiant ou leur adresse deezer.com) et des playlists (par leur adresse), ou l'un comme l'autre par son lien court `link.deezer.com`, dans le dossier de dépôt, qu'`import` range comme tout dépôt : désactivé tant qu'il n'est pas configuré, pour un usage personnel avec un compte payant. Un dry run ne lit que les métadonnées ; avec `--apply`, chaque album arrive dans le dossier de dépôt une fois complet, ses pistes indisponibles listées. Le dossier de dépôt du dashboard, le menu de partage d'Android (le dashboard installé en app) et une extension Chrome en demandent aussi ; voir [Télécharger depuis Deezer](#télécharger-depuis-deezer) plus bas.
- **`physical`** marque les albums possédés sur un support physique, ceux de votre collection Discogs, qui fait foi : `PHYSICAL` dans le commentaire de chacune de leurs pistes, sur lequel une bibliothèque virtuelle de Lyrion filtre, et l'identifiant de leur sortie. Une sortie ajoutée à la collection marque son album au passage suivant, une sortie retirée le démarque ; Discogs n'est que lu. Une sortie est l'album qui porte son identifiant, sinon l'album de même artiste et de même titre quelle que soit l'édition, une sortie de Various la compilation de son titre ; un album possédé en plusieurs éditions est chacune d'elles, physique tant que l'une est dans la collection ; un album seulement proche d'une sortie est une question sur le dashboard, ses tags peut-être à corriger. Un dry run ne lit que la collection ; voir [Albums physiques](#albums-physiques) plus bas.
- **`playcounts`**, avec Lyrion aussi, rend aux pistes de la bibliothèque les lectures et notes restées sur des fichiers renommés hors d'une passe : celles qu'un journal désigne aussitôt, les autres une fois choisies avec `--review` parmi les pistes dont le chemin ressemble le plus au leur. L'historique d'un fichier supprimé pour de bon peut être supprimé à la place. Elle recopie aussi les lectures du plugin vers les pistes pour lesquelles Lyrion n'en compte aucune, et celles de Lyrion vers les pistes pour lesquelles le plugin n'en compte aucune. La page **Lyrion** du dashboard liste ces orphelins, prend les réponses et met le passage en file.

## Lancement

Docker est la voie prévue. ffmpeg est dans l'image, et le build vérifie qu'il y mesure le volume : une image dont les outils échouent n'est jamais produite.

```bash
cp .env.example .env      # chemins de la bibliothèque, du dossier de dépôt et (facultatif) de Lyrion
mkdir state               # journaux, dernier passage, verrou, cache des métadonnées et historique des passages ; à créer avant le premier lancement
docker compose build
docker compose up -d      # watch, rangement à 02:00, enrichissement le dimanche à 03:00, dashboard sur :8080
journalctl -t music-librarian -f
```

Chaque passage garde aussi sa sortie dans le dossier d'état, d'où qu'il soit lancé (`watch`, `docker compose run` ou un shell) : `state/runs/<id>.log`, les 200 derniers passages étant listés dans `state/runs.db` (commande, début et fin, code de sortie, résumé).

Pour utiliser l'image publiée plutôt que de la construire, remplacer la section `build:` et la ligne `image:` de `docker-compose.yml` par `image: ghcr.io/werdeil/music-librarian:0.1` (ou `latest`), puis `docker compose pull`. Le tag `dev` suit `main` entre deux versions, sans autre test que la CI. Les images sont construites pour amd64 et arm64.

La bibliothèque et le dossier de dépôt doivent se trouver sous le dossier unique de `MUSIC_LIBRARIAN_VOLUME`, monté au même chemin que sur l'hôte : les déplacements restent des renommages et les chemins des journaux valent des deux côtés.

Lancements ponctuels, en dry-run sans `--apply` :

```bash
docker compose run --rm music-librarian organize --since
docker compose run --rm music-librarian import
docker compose run --rm music-librarian enrich
docker compose run --rm music-librarian scan        # ne modifie rien dans la bibliothèque
docker compose run --rm music-librarian tag "/srv/music/Library/Beyonce/4" --set albumartist=Beyoncé
docker compose run --rm music-librarian split
docker compose run --rm music-librarian split --review   # interactif, n'écrit que les décisions
docker compose run --rm music-librarian dedupe --review  # interactif, n'écrit que les alias
docker compose run --rm music-librarian physical         # lit la collection Discogs
docker compose run --rm music-librarian undo /state/journal/{date}.jsonl --apply
```

Sans Docker : Python 3.12, ffmpeg dans le `PATH` et `pip install .` (`pip install -r requirements.txt .` pour les versions testées), puis `music-librarian {commande} --help` (`music-librarian --version` pour la version).

## Configuration

| Variable | Rôle |
|---|---|
| `MUSIC_LIBRARIAN_ROOT` | Racine de la bibliothèque (`--root`) |
| `MUSIC_LIBRARIAN_INBOX` | Dossier de dépôt, hors de la bibliothèque pour qu'un serveur de musique ne l'indexe pas (`--inbox`) |
| `MUSIC_LIBRARIAN_STATE` | Journaux, date du dernier passage, verrou, cache des métadonnées, historique des passages, décisions de découpage des crédits, alias d'artistes, paroles attendues et les réponses sur les sorties Discogs (`--state-dir` ; `/state` dans l'image, `~/.local/state/music-librarian` sinon) |
| `LYRION_PERSIST_DB`, `LYRION_MUSIC_ROOT` | `persist.db` de Lyrion et racine de la bibliothèque vue par Lyrion ; sans eux, l'historique n'est pas reporté |
| `LYRION_URL` | Adresse de Lyrion, par exemple `http://lyrion:9000` (`--lyrion-url`) : une passe appliquée attend alors la fin du scan de Lyrion avant de modifier des fichiers et avant le report ; aucune attente sans elle, ni avec `--no-wait-scan` |
| `LYRION_USER`, `LYRION_PASSWORD` | Identifiants, si Lyrion en demande (`--lyrion-user` ; le mot de passe n'est lu que dans l'environnement) |
| `LYRION_RESCAN` | `1` demande un scan à Lyrion dès qu'une passe appliquée a déplacé ou ajouté des morceaux (`--lyrion-rescan`, il faut `LYRION_URL`), pour pouvoir désactiver le plugin AutoRescan de Lyrion ; les tags modifiés sans déplacement attendent le scan programmé de Lyrion, voir [docs/lyrion.md](docs/lyrion.md#asking-lyrion-for-a-scan) (en anglais) |
| `LYRION_SCAN_POLL`, `LYRION_SCAN_TIMEOUT` | Secondes entre deux interrogations pendant un scan (`5` par défaut, `--scan-poll`) et secondes d'attente d'un scan au plus (`900` par défaut, `--scan-timeout`) |
| `LYRICS_PROVIDERS` | Fournisseurs de paroles essayés dans l'ordre (défaut `lrclib,netease`, voir ci-dessous ; vide pour ne chercher aucunes paroles) |
| `MUSIXMATCH_TOKEN`, `LRCLIB_TIMEOUT` | Réglages facultatifs des fournisseurs |
| `EDITION_PROVIDERS` | Fournisseurs des éditions d'un album, cherchées depuis sa page du tableau de bord, tous interrogés à la fois (défaut `musicbrainz,discogs,itunes`, `discogs,musicbrainz,itunes` une fois `DISCOGS_TOKEN` renseigné ; vide pour n'en chercher aucune) |
| `DISCOGS_TOKEN` | Un jeton d'accès personnel Discogs (Settings, Developers, sur discogs.com), pour la recherche d'éditions et pour `physical`, qui lit la collection de son propriétaire : sans lui, Discogs n'est pas interrogé |
| `ITUNES_COUNTRY` | Le magasin où les éditions iTunes sont cherchées (défaut `us`) |
| `MUSIC_LIBRARIAN_LISTEN` | Adresse du dashboard, `[HÔTE:]PORT` (`watch --listen` ; le fichier compose fixe `8080`, et `WEB_PORT` le port de l'hôte) |
| `DEEZER_PRE_KEY`, `DEEZER_IV` | La clé et l'IV du déchiffrement du téléchargement Deezer, nécessaires toutes deux, avec un arl (voir plus bas) |
| `DEEZER_ARL` | Le cookie `arl` d'une session Deezer connectée ; facultatif, les réglages Deezer du dashboard en prennent un à sa place |
| `MUSIC_LIBRARIAN_WEB_HOSTS` | Noms par lesquels on atteint le dashboard, séparés par des virgules, en plus d'une adresse IP, d'un nom sans point et des suffixes locaux `.local`, `.lan`, `.home`, `.home.arpa`, `.internal` (`watch --web-hosts`) |

Le fichier compose lit ses propres variables dans `.env` ; `.env.example` les documente.

### Fournisseurs de paroles

[LRCLIB](https://lrclib.net) est une base ouverte avec une API publique. NetEase Cloud Music et Musixmatch sont interrogés par les points d'accès de leurs propres applications, qui ne sont pas des API publiques : ils peuvent changer ou bloquer les requêtes à tout moment, et leur usage peut contrevenir à leurs conditions d'utilisation. Musixmatch est donc désactivé par défaut ; l'ajouter à `LYRICS_PROVIDERS` (par exemple `lrclib,musixmatch,netease`) si vous l'acceptez. NetEase peut être retiré de la même façon.

### Genres

`import` et `enrich` réécrivent le genre de chaque piste dans l'orthographe de la liste des genres validés, `state/genres.txt`. Le premier scan de toute la bibliothèque (`scan`, ou l'`enrich` hebdomadaire) l'écrit quand il n'y en a pas : chaque genre de la bibliothèque y devient un genre validé, donc rien ne change au départ ; d'ici là, les genres ne sont pas touchés. Chaque ligne est un genre validé, suivi au besoin de deux-points et des noms qui le désignent (`Rap / Hip-hop / RnB: rap, hip hop`) : pour réunir deux orthographes, passer l'une après les deux-points de l'autre ; pour renommer un genre validé, changer son nom et garder l'ancien après les deux-points, pour que ses pistes soient réécrites plutôt que signalées inconnues. Les noms sont comparés sans tenir compte de la casse, des accents, des espaces ni de la ponctuation, et un tag qui porte plusieurs genres (`Rock; Pop`) prend le premier que la liste connaît. Un genre inconnu de la liste, importé ou saisi à la main, est laissé tel quel et signalé `UNKNOWN` : la revue des genres du tableau de bord demande s'il faut le rattacher à un genre validé ou le garder tel quel comme nouveau genre, puis `enrich` l'aligne une fois son dry run appliqué.

Le genre d'un album peut aussi être pris dans ses éditions, depuis sa page du tableau de bord : la liste des éditions montre le genre que donne chaque fournisseur (le genre Discogs, le genre principal iTunes, les genres MusicBrainz de la release que nomme son MBID), et **Prendre** met dans le formulaire le genre validé que la liste lui associe, comme pour l'année.

Si `MUSIC_LIBRARIAN_GENRES` ou `GENRE_LOOKUP` est encore définie, `watch` prévient au démarrage : aucune n'est plus lue, une liste gardée ailleurs est à déplacer dans `state/genres.txt`.

### Albums physiques

Avec `DISCOGS_TOKEN` renseigné, `docker compose run --rm music-librarian physical --apply` écrit `PHYSICAL` dans le commentaire des pistes de chaque album de votre collection Discogs, et le retire de celui des autres ; la commande `watch` de `docker-compose.yml` le fait chaque dimanche à 4 h (`--physical-at "sun 04:00"`), créneau laissé de côté sans le token. Dans Lyrion, le plugin [Virtual Library Creator](https://github.com/AF-1/lms-virtuallibrarycreator) en fait ensuite une bibliothèque virtuelle, avec son filtre Comment contenant `PHYSICAL`. Le rapprochement des sorties, les pages du dashboard et les réglages du plugin sont dans [docs/physical.md](docs/physical.md) (en anglais).

### Télécharger depuis Deezer

`deezer` est une réécriture en Python de [deezer-music-download](https://github.com/werdeil/deezer-music-download), réservée à un usage personnel avec un compte Deezer payant : télécharger peut aller contre les conditions d'utilisation de Deezer, la fonction est donc désactivée par défaut et aucune clé n'est fournie. Définissez `DEEZER_PRE_KEY` et `DEEZER_IV` (la clé et l'IV du déchiffrement des flux, à trouver vous-même), puis donnez le cookie `arl` de votre session Deezer sur le dashboard (environnement de la vue d'ensemble, Deezer, **réglages**), qui le vérifie auprès de Deezer, ou dans `DEEZER_ARL`. Le jeton de licence que Deezer demande est lu depuis l'arl, et relu quand il expire. Ensuite, `docker compose run --rm music-librarian deezer <identifiant ou adresse d'album> --apply` dépose l'album dans le dossier de dépôt. Où trouver ces valeurs, le dialogue et les réglages du dashboard, l'extension Chrome d'[`extensions/chrome`](extensions/chrome) et le sens de ses messages sont dans [docs/deezer.md](docs/deezer.md) (en anglais).

## Sécurité

Le dashboard n'a pas d'authentification, par choix : quiconque atteint son port voit les chemins de la bibliothèque, le dossier de dépôt et la sortie de chaque passage, et peut lancer n'importe quelle commande sur la bibliothèque ou ajouter des fichiers au dossier de dépôt, ou y télécharger depuis Deezer quand c'est configuré. Gardez-le sur le réseau de la maison : pas de redirection de port, pas de reverse proxy public. Pour y accéder de l'extérieur, rejoignez le réseau par un VPN comme WireGuard ou Tailscale. Un autre site ne peut pas l'atteindre par un nom à lui (DNS rebinding) : le dashboard ne répond qu'à une adresse IP, à un nom local et aux noms de `MUSIC_LIBRARIAN_WEB_HOSTS` ; détails dans [docs/web.md](docs/web.md#security) (en anglais).

## Documentation

En anglais :

- [Dashboard](docs/web.md) : ce qu'il permet, les règles qu'il respecte, et les états d'un passage
- [Règles de nommage](docs/naming-rules.md) : construction des chemins cibles, et quand un fichier est considéré en place
- [Découpage des crédits](docs/splitting.md) : quels compositeurs et artistes sont découpés, et le fichier de décisions
- [Unification des noms d'artistes](docs/dedupe.md) : quels noms sont regroupés, et le fichier d'alias
- [Historique Lyrion : report et lectures orphelines](docs/lyrion.md)
- [Télécharger depuis Deezer](docs/deezer.md) : configuration, ligne de commande, dashboard, extension Chrome et dépannage
- [Albums physiques](docs/physical.md) : la collection Discogs marquée dans les tags, le rapprochement d'une sortie et la bibliothèque virtuelle de Lyrion
- [Architecture](docs/architecture.md) : organisation du paquet et déroulé de chaque commande, étape par étape

## Développement

```bash
pip install -r requirements-dev.txt -e .
python -m pytest -q    # demande ffmpeg
pylint src tests
```

Voir [CONTRIBUTING.md](CONTRIBUTING.md) avant d'ouvrir une pull request, et les [releases](https://github.com/werdeil/music-librarian/releases) pour les changements entre versions (en anglais).

## Licence

[MIT](LICENSE)
