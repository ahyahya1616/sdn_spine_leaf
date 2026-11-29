#!/usr/bin/env python3
"""
Point d'entrée CLI de l'Atelier 6 — Optimisation du routage Leaf-Spine (SDN / ONOS).

Commandes :
  python traffic_engineering.py discover
  python traffic_engineering.py admit <src> <dst> --mode static|dynamic [--interval 12]
  python traffic_engineering.py status
  python traffic_engineering.py clear
"""

import argparse
import sys

from onos_api import Onos
from sdn_te.commands import cmd_admit, cmd_clear, cmd_discover, cmd_status
from sdn_te.config import DEFAULT_INTERVAL_SEC


def build_parser():
    parser = argparse.ArgumentParser(
        description="Atelier 6 SDN Leaf-Spine — Admission statique ou dynamique via ONOS REST."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("discover", help="Découvrir les OVS, liens ACTIVE et 2 chemins par paire.")

    p_admit = sub.add_parser("admit", help="Admettre une paire d'hôtes (6 règles aller/retour).")
    p_admit.add_argument("src", help="Hôte source (ex. h1 ou 10.0.0.1)")
    p_admit.add_argument("dst", help="Hôte destination (ex. h3 ou 10.0.0.3)")
    p_admit.add_argument(
        "--mode",
        choices=("static", "dynamic"),
        required=True,
        help="Mode d'admission : static (Spine 1) ou dynamic (chemin le moins chargé).",
    )
    p_admit.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SEC,
        help=f"Intervalle entre les deux mesures /statistics/ports en secondes (défaut : {DEFAULT_INTERVAL_SEC}).",
    )

    sub.add_parser("status", help="Afficher les règles de l'atelier, leur état et leurs compteurs.")
    sub.add_parser("clear", help="Supprimer uniquement les règles installées par l'atelier.")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    api = Onos()
    dispatch = {
        "discover": cmd_discover,
        "admit": cmd_admit,
        "status": cmd_status,
        "clear": cmd_clear,
    }
    try:
        dispatch[args.command](api, args)
    except Exception as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
