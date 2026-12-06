# Parlarr

**Colour-coded language-learning subtitles for your Sonarr and Radarr library.**

Parlarr is a self-hosted, *arr-style web app. For the language you are learning it writes an
`.ass` subtitle file next to each video. Every line of dialogue shows the original words in
colour, a word-for-word gloss in your own language in the same colours, and a natural
translation, with an optional transliteration line for non-Latin scripts.

Any language to any language: Parlarr does not restrict language pairs. The language you are
learning and your own language can be any two of the languages Parlarr knows, which include every
language Sonarr and Radarr list, so Japanese glossed in German works just like French glossed in
English. When Parlarr transcribes the audio, the spoken language must be one your transcription
model handles, and the quality of the gloss and the translation depends on the AI model you
choose.

![Parlarr's movie library](screenshots/library-movies.png)

## What watching with Parlarr looks like

Three real scenes, each with the subtitles Parlarr wrote for it: a short film in Spanish, a TV
debate in French and a short film in Hindi. Here they are glossed in English; yours are glossed
in your own language. Tap or click a scene to see it full size.

[![A young woman with dark hair and a fringe leans towards the camera in a dim room lit in red. Parlarr’s subtitle shows the Spanish line “¿Vos querés que yo vaya o no?” with each word in its own colour, the English gloss “you want that I go or not” under the words in the same colours, and the translation “Do you want me to come or not?”](/img/frames/es-1280.jpg)](/img/frames/es-1920.webp)

**Spanish**, glossed in English. From *Pasión Oriental* (2017) by Santiago Korovsky,
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/),
[source page](https://commons.wikimedia.org/wiki/File:Pasi%C3%B3n_Oriental.webm). Subtitles
added by Parlarr.

[![A presenter in a dark suit and a striped tie speaks in a television studio, a city skyline behind him. Parlarr’s subtitle shows the French line “Et tout à l'heure, nous allons revenir évidemment là-dessus” with each word in its own colour, the English gloss “and all at the hour we go come back obviously on that” under the words in the same colours, and the translation “And of course we'll come back to that later”.](/img/frames/fr-1280.jpg)](/img/frames/fr-1920.webp)

**French**, glossed in English. From *Washington Forum: La crise politique au Togo, marquée par
des manifestations de l’opposition et des contre-manifestations du parti au pouvoir* (2017) by
Voice of America (VOA Afrique),
[public domain](https://commons.wikimedia.org/wiki/Template:PD-USGov-VOA),
[source page](https://commons.wikimedia.org/wiki/File:Washington_Forum-_La_crise_politique_au_Togo,_marqu%C3%A9e_par_des_manifestations_de_l%E2%80%99opposition_et_des_contre-manifestations_du_parti_au_pouvoir.webm).
Subtitles added by Parlarr.

[![A smiling man in a checked jacket sits at a desk and gestures with one hand. Parlarr’s subtitle shows the Hindi line “हमारी नेहा भी उन में से एक है” with each word in its own colour, the romanisation “hamārī Nehā bhī un meṃ se ek hai” and the English gloss “our Neha also them in from one is” under the words in the same colours, and the translation “Our Neha is one of them too.”](/img/frames/hi-1280.jpg)](/img/frames/hi-1920.webp)

**Hindi**, glossed in English, with a romanisation in Latin letters. From *The College Fees*
(2018) by Deepak Ramteke, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
[source page](https://archive.org/details/TheCollegeFeesShortFilm). Subtitles added by Parlarr.

## Two layouts

**Inline** centres each line and lets the colours carry the alignment:

![Inline layout: an invented French line with its gloss and translation](examples/example-inline.png)

**Column**, the layout of the scenes above, places each gloss directly under its word, measured
with the real font:

![Column layout: the same line with each gloss under its word](examples/example-column.png)

Both frames were rendered by Parlarr's renderer and libass from an invented line of dialogue
(`scripts/render_examples.py`). The `.ass` files are in `docs/examples/` of the repository.

## Features

--8<-- "README.md:features"

## Where to start

1. [Install Parlarr](install.md) with Docker, Compose, Unraid, Synology, TrueNAS or Portainer.
2. Follow the [first-run setup](setup.md).
3. Connect [Sonarr, Radarr, Bazarr and your media server](guides/integrations.md).
4. Set up [transcription](guides/transcription.md), for example on a Mac, and a
   [translation provider](guides/translation.md).

Every setting is listed in the [configuration reference](reference/configuration.md), and every
endpoint of the HTTP API in the [API reference](reference/api.md).
