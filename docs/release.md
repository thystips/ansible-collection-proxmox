# Préparation et publication d'une release

Ce document décrit la préparation locale d'une release de `thystips.proxmox`
(exemple : `0.0.1-alpha.1`). Il ne constitue pas une autorisation de fusion,
de tag ou de publication.

## 1. Changelog (`antsibull-changelog`)

1. Vérifier que `galaxy.yml` porte déjà la version cible (`version: 0.0.1-alpha.1`).
   Ne pas bumper `galaxy.yml` dans la PR de préparation si la version est déjà bonne.
2. Ajouter un unique fragment `changelogs/fragments/<version>.yml` contenant
   `release_summary` **sous forme de chaîne** reStructuredText (pas une liste) :

   ```yaml
   ---
   release_summary: |
     First alpha release of ``thystips.proxmox`` 0.0.1. ...
   ```

   Documentation officielle :
   <https://docs.ansible.com/projects/antsibull-changelog/changelogs/#changelog-fragment-categories>.
3. Valider les fragments puis compiler :

   ```sh
   antsibull-changelog lint
   antsibull-changelog release --version 0.0.1-alpha.1
   ```

4. Avec `keep_fragments: false`, les fragments sont supprimés et
   `changelogs/changelog.yaml` est mis à jour. Vérifier que les sections
   `breaking_changes` et `security_fixes` sont présentes dans les notes.
5. `changelogs/.plugin-cache.yaml` est un cache local : il est ignoré par Git
   (`.gitignore`) et exclu du tarball Galaxy (`build_ignore`). Ne jamais le committer.
6. `changelogs/` est exclu d'`ansible-lint` (`.ansible-lint.yml`) car
   `antsibull-changelog` impose son propre format YAML.

Particularités constatées avec `antsibull-changelog` 0.38.0 :

- `changelog_filename` et `changelog_filename_depth` dans `changelogs/config.yaml`
  sont des clés historiques ignorées par la 0.38.0 : le fichier généré est
  `changelogs/CHANGELOG-v0.0.rst` (modèle par défaut `CHANGELOG-v%s.rst`).
- L'entrée `0.0.1-alpha.1` existait déjà dans `changelogs/changelog.yaml`
  (scaffold initial, clé renommée avant la première publication). Sans
  `--update-existing`, la commande émet
  `WARNING release 0.0.1-alpha.1 already exists` (code retour 0) et ignore les
  nouveaux fragments. Avec `--update-existing` (utilisé pour intégrer les
  correctifs E2E sans `--date`), deux particularités apparaissent :
  - la commande émet `WARNING Found no release_summary section in the changelog
    for this release` si aucun nouveau fragment ne porte `release_summary`, même
    si le `release_summary` déjà compilé dans `changelog.yaml` est conservé ;
  - l'option `--date` prend la date du jour par défaut et écrit
    `release_date: 'YYYY-MM-DD'` dans `changelog.yaml` : supprimer cette ligne
    après compilation pour ne pas figer une date artificielle. Pour régénérer
    uniquement le RST sans toucher au YAML ni ajouter de date, utiliser
    `antsibull-changelog generate 0.0.1-alpha.1`.
  Sans `release_date`, `antsibull-changelog lint-changelog-yaml` signale
  `release_date is expected to be <class 'str'>, but got None` (déjà vrai sur
  le scaffold initial). La date sera fixée lors de la release effective avec
  `--update-existing --date YYYY-MM-DD`, sans masquer l'avertissement.

## 2. Gates CI et contrôle de version (`galaxy.yml`)

Le workflow `.forgejo/workflows/galaxy.yml` se déclenche sur `push` de tag `v*`
et ne publie qu'après réussite des gates dans le même workflow :

- `ci` appelle `./.forgejo/workflows/ci.yml` via `on.workflow_call` (build sans
  `[WARNING]:`, syntax-check des 9 rôles, tests unitaires, `ansible-test sanity`).
- `lint` appelle `./.forgejo/workflows/lint.yml` via `on.workflow_call`
  (`ansible-lint` profil production).
- `publish` déclare `needs: [ci, lint]` et `environment: release`, sans `if:`
  de contournement.
- Aucun `secrets:` n'est passé aux jobs `ci` et `lint` : les workflows réutilisés
  ne reçoivent aucun secret du dépôt. `permissions: contents: read` reste défini
  au niveau de chaque workflow.
- Les étapes `actions/checkout` ne forcent pas `ref:` : sur un push de tag,
  elles vérifient le SHA/référence de l'événement (le tag poussé).
- Avant le build/publish, une étape Python compare strictement
  `os.environ["GITHUB_REF_NAME"]` à `"v" + galaxy.yml["version"]` et échoue si
  différent. Aucune expression `${{ }}` n'interpole la référence dans `run:`.

Références Forgejo officielles (v16.0, version de l'instance cible
`git.thystips.cloud` : `16.0.6+gitea-1.22.0`, soit `forgejo/runner/v12`
`v12.13.2`) :

- `on.workflow_call` : <https://forgejo.org/docs/v16.0/user/actions/reference/#onworkflow_call>
- `jobs.<job_id>.uses` (chemin local `./.forgejo/workflows/...`) :
  <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_iduses>
- `jobs.<job_id>.needs` : <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_idneeds>
- `jobs.<job_id>.secrets` (aucun héritage sans `secrets:`) :
  <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_idsecrets>
- Exemple officiel de bout en bout (`needs` sur job `uses` local, secrets non
  transmis sans `secrets:`) :
  <https://code.forgejo.org/forgejo/end-to-end/src/branch/main/actions/example-workflow-call-expansion>
- Vérifié dans les sources `v16.0.6` : `services/actions/reusable_workflows.go`
  lit les workflows réutilisés locaux depuis le commit exact de l'événement
  (`gitRepo.GetCommit(commitSHA)`), et `services/actions/secret.go`
  (`getSecretsOfInnerWorkflowCall`) ne transmet les secrets que via
  `secrets: inherit` ou un mapping `secrets:` explicite.

## 3. Prérequis externes et validation

- **Environnement protégé (carte `e75f7381-6787-4932-9817-7fb20b59ae04`)** :
  `GALAXY_API_KEY` doit être limité à l'environnement `release` dans Forgejo
  (Settings > Actions > Secrets) par un administrateur du dépôt. La clé est
  écrite dans `~/.ansible/galaxy_token` (`0700`/`0600`), jamais en argv.
  Limite connue : les références de workflow Forgejo v16.0 et v17 documentent
  `workflow_call`, `uses`, `needs` et `secrets`, mais pas
  `jobs.<job_id>.environment` (absent aussi du modèle `Job` de
  `forgejo/runner/v12 v12.13.2`) ; la clé `environment: release` matérialise le
  contrat attendu dans le YAML, sans garantir à elle seule l'application d'une
  protection côté instance (à compléter par la configuration Forgejo de la carte
  e75f7381, ex. tags `v*` protégés et restriction du secret).
- **Validation de fusion** : la carte release interdit tout merge sans
  validation explicite et séparée de ThysTips.
- **Tests E2E** : les scénarios lourds (Molecule/Incus, Vagrant) restent sous la
  responsabilité de ThysTips et ne sont pas exécutés par la préparation locale.
- **Aucune publication automatique depuis la préparation** : la préparation
  locale ne crée ni commit, ni push, ni tag, ni publication Galaxy.
