# ci-fix-repro

Reproduktion historischer CI-Fehler fuer eine Bachelorarbeit (LLM-basierte Korrekturvorschlaege fuer fehlgeschlagene CI-Pipelines).
Die Workflows laden Quellcode oeffentlicher Repositories zur Laufzeit, fuehren dort einen fehlgeschlagenen Schritt aus und notieren nur das Ergebnis. Es werden keine Secrets verwendet.
