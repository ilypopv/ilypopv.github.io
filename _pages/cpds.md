---
layout: archive
title: "Certificates of Professional Development"
permalink: /certificates/
author_profile: true

cpds:
  en:
    - title: Statistics, R and data analysis
      pdf: /files/cpds/EN/pdfs/Statistics, R and data analysis.pdf
      png: /files/cpds/EN/pngs/Statistics, R and data analysis.png

    - title: Python and Linux for bioinformatics and biology
      pdf: /files/cpds/EN/pdfs/Python and Linux for bioinformatics and biology.pdf
      png: /files/cpds/EN/pngs/Python and Linux for bioinformatics and biology.png

    - title: Integrating AI into scientific work
      pdf: /files/cpds/EN/pdfs/Integrating AI into scientific work.pdf
      png: /files/cpds/EN/pngs/Integrating AI into scientific work.png

  ru:
    - title: Analysis of NGS data
      pdf: /files/cpds/RU/pdfs/Analysis of NGS data.pdf
      png: /files/cpds/RU/pngs/Analysis of NGS data.png

    - title: Python for data analysis in science
      pdf: /files/cpds/RU/pdfs/Python for data analysis in science.pdf
      png: /files/cpds/RU/pngs/Python for data analysis in science.png

    - title: Statistics, R and data analysis
      pdf: /files/cpds/RU/pdfs/Statistics, R and data analysis.pdf
      png: /files/cpds/RU/pngs/Statistics, R and data analysis.png

    - title: Integrating AI into scientific work
      pdf: /files/cpds/RU/pdfs/Integrating AI into scientific work.pdf
      png: /files/cpds/RU/pngs/Integrating AI into scientific work.png

    - title: Fundamentals of Theranostics
      pdf: /files/cpds/RU/pdfs/Fundamentals of Theranostics.pdf
      png: /files/cpds/RU/pngs/Fundamentals of Theranostics.png
    
    - title: Safety of work with microorganisms of pathogenicity groups III–IV
      pdf: /files/cpds/RU/pdfs/Safety of work with microorganisms of pathogenicity groups III-IV.pdf
      png: /files/cpds/RU/pngs/Safety of work with microorganisms of pathogenicity groups III-IV.png

    - title: Commercialisation of innovative projects
      pdf: /files/cpds/RU/pdfs/Commercialisation of innovative projects.pdf
      png: /files/cpds/RU/pngs/Commercialisation of innovative projects.png
---

## English 🇬🇧
{% from "certificates_grid.html" import certificates_grid %}
{{ certificates_grid(page.cpds.en) }}

## Russian 🇷🇺
{{ certificates_grid(page.cpds.ru) }}