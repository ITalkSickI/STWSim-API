-- Beispiel für eine lokale MySQL-/MariaDB-Installation. Benutzer und
-- Herkunftshost vorab an das tatsächlich eingerichtete API-Konto anpassen.
-- Voraussetzung: 001_projekte.sql nach Datenbanksicherung ausführen.
-- Als Datenbankadministrator ausführen, NICHT als stwsim_app.
-- Kein neuer Benutzer, kein Passwortwechsel, keine globalen Rechte.
GRANT SELECT, INSERT, UPDATE
ON stwsim_einfach.stwsim_projekte
TO 'stwsim_app'@'localhost';
GRANT SELECT ON stwsim_einfach.betriebsstellen TO 'stwsim_app'@'localhost';
GRANT SELECT ON stwsim_einfach.gleise TO 'stwsim_app'@'localhost';
GRANT SELECT ON stwsim_einfach.zuege TO 'stwsim_app'@'localhost';
GRANT SELECT ON stwsim_einfach.verkehrsregeln TO 'stwsim_app'@'localhost';
GRANT SELECT, UPDATE (gleis, ankunft, abfahrt, durchfahrt, tag_offset)
ON stwsim_einfach.fahrplan TO 'stwsim_app'@'localhost';
