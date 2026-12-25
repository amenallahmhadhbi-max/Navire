"""
Test de connexion à Neo4j Aura.

Usage (PowerShell, dans le dossier du projet) :
    $env:NEO4J_URI='neo4j+s://XXXXXXXX.databases.neo4j.io'
    $env:NEO4J_USER='le_username_affiché_dans_la_console'
    $env:NEO4J_PASSWORD='le_mot_de_passe'
    python test_neo4j.py

Les identifiants ne sont jamais écrits dans le fichier.
"""
import os
import sys

from neo4j import GraphDatabase
from neo4j.exceptions import AuthError, ServiceUnavailable

uri = os.environ.get("NEO4J_URI")
user = os.environ.get("NEO4J_USER")
password = os.environ.get("NEO4J_PASSWORD")

if not (uri and user and password):
    sys.exit("Variables manquantes : définissez NEO4J_URI, NEO4J_USER et NEO4J_PASSWORD.")

print(f"URI : {uri}")
print(f"Utilisateur : {user} | longueur du mot de passe : {len(password)} caractères")

try:
    with GraphDatabase.driver(uri, auth=(user, password)) as driver:
        driver.verify_connectivity()
        print("Connexion OK")
        with driver.session() as session:
            n = session.run("MATCH (n) RETURN count(n) AS n").single()["n"]
            r = session.run("MATCH ()-[r]->() RETURN count(r) AS r").single()["r"]
            print(f"Le graphe contient {n} noeuds et {r} relations (attendu : 17 et 28).")
            for rec in session.run("MATCH (l:Leg) RETURN l.id AS id, l.distanceNm AS d ORDER BY id"):
                print(f"  {rec['id']} : {rec['d']} nm")
except AuthError:
    sys.exit("Échec d'authentification : le nom d'utilisateur ou le mot de passe est incorrect.")
except ServiceUnavailable as e:
    sys.exit(f"Serveur injoignable (adresse incorrecte, instance en pause ou réseau bloqué) : {e}")