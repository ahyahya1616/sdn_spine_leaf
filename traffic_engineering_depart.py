"""Squelette FACULTATIF : compléter les fonctions, puis construire la CLI."""
from onos_api import Onos

APP = 'org.lab.atelier6'
PRIORITY = 40000
CAPACITY = 10.0

def device(n):
    return f'of:{n:016x}'

def discover_paths(links, source, destination):
    # TODO : utiliser les liens dirigés ONOS et leurs ports ; vérifier l'aller et le retour.
    raise NotImplementedError

def measure_rates(first, second):
    # TODO : indexer (device, port), calculer les deltas bytesSent / durationSec.
    # Refuser les compteurs réinitialisés et les échantillons non renouvelés.
    raise NotImplementedError

def select_path(paths, rates, mode):
    # TODO : comparer la charge maximale des liens de chaque chemin ; priorité Spine 1 en cas d'égalité.
    raise NotImplementedError

def build_rules(path, source, destination):
    # TODO : 3 règles aller + 3 retour, IP source/destination /32, OUTPUT, priorité 40000.
    raise NotImplementedError

if __name__ == '__main__':
    api = Onos()
    print(api.get('devices'))
    print('Compléter les fonctions puis ajouter les commandes discover, admit, status, clear.')
