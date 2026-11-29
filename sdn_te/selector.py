"""Calcul des scores de charge et sélection du chemin (statique ou dynamique)."""

from sdn_te.config import SPINE_1, TIE_TOLERANCE_MBPS, short_name


def _evaluate_paths(paths, rates):
    """Calcule le score (= max des 4 ports fabric aller/retour) pour chaque chemin."""
    if rates is None:
        raise ValueError("Mesures de débits absentes : décision dynamique refusée.")

    evaluated = []
    for path in paths:
        port_details = []
        for mp in path["monitored_ports"]:
            key = (mp["device"], mp["port"])
            if key not in rates:
                raise ValueError(
                    f"Mesure indispensable manquante pour le port "
                    f"{short_name(mp['device'])}:{mp['port']} sur {path['spine_label']}."
                )
            port_details.append(
                {
                    "direction": mp["direction"],
                    "link": f"{short_name(mp['from'])}:{mp['port']}->{short_name(mp['to'])}",
                    "device": mp["device"],
                    "port": mp["port"],
                    "rate_mbps": rates[key],
                }
            )
        evaluated.append(
            {
                "path": path,
                "spine": path["spine"],
                "spine_label": path["spine_label"],
                "score_mbps": max(d["rate_mbps"] for d in port_details),
                "port_details": port_details,
            }
        )
    return evaluated


def select_path(paths, rates, mode: str, tolerance: float = TIE_TOLERANCE_MBPS):
    """
    Sélectionne le chemin selon `mode` :
      - 'static'  : impose Spine 1 (s1).
      - 'dynamic' : choisit le chemin au score minimal ; priorité Spine 1 si écart <= 0,05 Mbit/s.
    """
    if mode not in ("static", "dynamic"):
        raise ValueError(f"Mode invalide '{mode}'. Utiliser 'static' ou 'dynamic'.")
    if not paths:
        raise ValueError("Aucun chemin disponible entre la source et la destination.")

    if mode == "static":
        for path in paths:
            if path["spine"] == SPINE_1:
                return {
                    "mode": "static",
                    "path": path,
                    "scores": [],
                    "reason": "Mode statique : sélection imposée sur Spine 1 (s1).",
                }
        raise ValueError("Mode statique impossible : le chemin via Spine 1 (s1) est indisponible.")

    evaluated = _evaluate_paths(paths, rates)

    if len(evaluated) == 1:
        only = evaluated[0]
        return {
            "mode": "dynamic",
            "path": only["path"],
            "scores": evaluated,
            "reason": (
                f"Un seul chemin disponible ({only['spine_label']}, "
                f"score = {only['score_mbps']:.3f} Mbit/s) ; l'autre chemin est indisponible."
            ),
        }

    best = min(evaluated, key=lambda item: (item["score_mbps"], item["spine"]))
    spine1 = next((item for item in evaluated if item["spine"] == SPINE_1), None)

    if spine1 is not None and abs(spine1["score_mbps"] - best["score_mbps"]) <= tolerance:
        chosen = spine1
        other = min((e for e in evaluated if e["spine"] != chosen["spine"]), key=lambda e: e["score_mbps"])
        if abs(other["score_mbps"] - chosen["score_mbps"]) <= tolerance:
            reason = (
                f"Égalité dans la tolérance de {tolerance:.2f} Mbit/s "
                f"({chosen['spine_label']} = {chosen['score_mbps']:.3f} Mbit/s vs "
                f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s) "
                f"-> priorité Spine 1 (s1)."
            )
        else:
            reason = (
                f"{chosen['spine_label']} est le moins chargé "
                f"({chosen['score_mbps']:.3f} Mbit/s vs "
                f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s)."
            )
    else:
        chosen = best
        other = min((e for e in evaluated if e["spine"] != chosen["spine"]), key=lambda e: e["score_mbps"])
        reason = (
            f"{chosen['spine_label']} est le moins chargé "
            f"({chosen['score_mbps']:.3f} Mbit/s vs "
            f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s)."
        )

    return {
        "mode": "dynamic",
        "path": chosen["path"],
        "scores": evaluated,
        "reason": reason,
    }
