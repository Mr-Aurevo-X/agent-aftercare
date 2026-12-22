# agent-aftercare

**Ton IA a fini. Qu'a-t-elle fait, qu'a-t-elle oublié, et peux-tu revenir en arrière ?**

[English](README.md)

Six skills pour Claude Code, une seule installation. Ils lisent l'historique déjà présent sur ton
ordinateur et répondent aux questions qui viennent *après* le travail.

| Commande | Question |
|---|---|
| `/aftercare:receipt` | Qu'est-ce que l'IA a installé, changé, supprimé ou publié ? |
| `/aftercare:loose-ends` | Qu'est-ce qu'on a commencé sans jamais finir ? |
| `/aftercare:bring-back` | Puis-je retrouver l'ancienne version de ce fichier ? |
| `/aftercare:safe-to-publish` | Ce dépôt montre-t-il quelque chose de privé ? |
| `/aftercare:rules` | Pourquoi me demande-t-elle toujours la même chose ? |
| `/aftercare:blame` | Qu'est-ce qui a changé juste avant la panne ? *(Windows)* |

Tu peux aussi demander simplement : *« où j'en étais ? »*, *« retrouve la version d'hier de config.json »*.

## Installation

Il faut Python 3.10+. `blame` demande Windows 10/11 à la place. Dans Claude Code :

```text
/plugin marketplace add Mr-Aurevo-X/agent-aftercare
/plugin install aftercare@agent-aftercare
```

Tu as déjà agent-did-what, stop-asking-me ou pc-blame ? Ils sont inclus ici sous les noms
`receipt`, `rules` et `blame` : désinstalle les versions séparées pour éviter les doublons.

## Ce que ça donne

```text
LOOSE-ENDS  last 14 days, 31 sessions   (read-only, exemple inventé)

THE AGENT ASKED, YOU NEVER ANSWERED (2)
  2026-01-12  4f1c09aa  Paiement boutique  [shop]
      Je corrige aussi l'arrondi des remboursements ?

GIT WORK NOT SAVED OR NOT SENT, RIGHT NOW (1)
  /home/you/shop  3 commits not pushed
```

## Engagements

- **Les scripts lisent.** Seul `bring-back --save` écrit, dans un nouveau fichier, et il refuse
  d'écraser. L'agent a pour consigne de demander avant de modifier quoi que ce soit.
- **Ni réseau, ni dépendance.** Ton agent lit en revanche le résultat, selon ses propres règles de
  confidentialité.
- **Les formes de secrets connues sont masquées.** Le masquage peut en rater un.
- **Un indice n'est pas une preuve**, et chaque skill le rappelle.

## Limites

- Seulement l'historique de Claude Code, qui efface l'ancien : au bout de 30 jours par défaut.
- `loose-ends` et `rules` comprennent le français et l'anglais.
- `bring-back` ne retrouve pas ce qu'une commande ou un script a modifié, ni ce que tu as changé toi-même.
- `safe-to-publish` connaît les clés courantes et les traces personnelles. Il n'ouvre ni les images
  ni les documents. Pour les clés seules, [gitleaks](https://github.com/gitleaks/gitleaks) va plus loin.

Fonctionnement : [docs/design.md](docs/design.md). Tests : `python -m unittest discover -s tests`. Licence : MIT.
