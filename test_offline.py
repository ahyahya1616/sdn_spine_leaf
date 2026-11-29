#!/usr/bin/env python3
"""Tests hors-ligne sur exemple_liens.json et exemple_statistiques.json + cas limites."""

import copy
import json
from pathlib import Path

from traffic_engineering import (
    SPINE_1,
    SPINE_2,
    build_rules,
    discover_paths,
    measure_rates,
    select_path,
)

BASE = Path(__file__).resolve().parent


def main():
    liens = json.loads((BASE / "exemple_liens.json").read_text(encoding="utf-8"))
    stats = json.loads((BASE / "exemple_statistiques.json").read_text(encoding="utf-8"))

    # 1. Découverte des chemins pour les 3 paires
    for src, dst in [("h1", "h2"), ("h1", "h3"), ("h2", "h3")]:
        paths = discover_paths(liens, src, dst)
        assert len(paths) == 2, f"Attendu 2 chemins pour {src}-{dst}, obtenu {len(paths)}"
        assert [p["spine"] for p in paths] == [SPINE_1, SPINE_2]
    print("[OK] Test 1 : découverte de 2 chemins bidirectionnels pour chaque paire.")

    # 2. Mesure des débits sur exemple_statistiques.json
    rates = measure_rates(stats["first"], stats["second"])
    s1_p3 = rates[(SPINE_1, 3)]
    s2_p3 = rates[(SPINE_2, 3)]
    assert abs(s1_p3 - 8.0) < 1e-6, f"Attendu 8.0 Mbit/s sur s1:3, obtenu {s1_p3}"
    assert abs(s2_p3 - 0.0) < 1e-6, f"Attendu 0.0 Mbit/s sur s2:3, obtenu {s2_p3}"
    print(f"[OK] Test 2 : calcul des débits exact (s1:3 = {s1_p3:.3f} Mbit/s, s2:3 = {s2_p3:.3f} Mbit/s).")

    # 3. Sélection dynamique pour h2 -> h3 (Spine 1 à 8 Mbit/s, Spine 2 à 0 Mbit/s -> Spine 2)
    paths_h2_h3 = discover_paths(liens, "h2", "h3")
    dec_dyn = select_path(paths_h2_h3, rates, mode="dynamic")
    assert dec_dyn["path"]["spine"] == SPINE_2, f"Attendu Spine 2, obtenu {dec_dyn['path']['spine']}"
    print(f"[OK] Test 3 : admission dynamique h2->h3 choisit Spine 2 ({dec_dyn['reason']}).")

    # 4. Sélection statique pour h2 -> h3 (impose Spine 1 même si chargé)
    dec_stat = select_path(paths_h2_h3, rates, mode="static")
    assert dec_stat["path"]["spine"] == SPINE_1
    print("[OK] Test 4 : admission statique h2->h3 impose Spine 1.")

    # 5. Égalité au repos / tolérance 0,05 Mbit/s -> priorité Spine 1
    idle_rates = {k: 0.0 for k in rates}
    idle_rates[(SPINE_1, 3)] = 0.04  # écart 0,04 <= 0,05 Mbit/s -> Spine 1 doit gagner
    dec_tie = select_path(paths_h2_h3, idle_rates, mode="dynamic")
    assert dec_tie["path"]["spine"] == SPINE_1
    print(f"[OK] Test 5 : tolérance d'égalité (0,04 <= 0,05 Mbit/s) -> priorité Spine 1.")

    # 6. Construction des 6 règles OpenFlow 1.3 (3 aller + 3 retour)
    rules = build_rules(dec_dyn["path"], "h2", "h3")
    assert len(rules) == 6
    for r in rules:
        assert r["priority"] == 40000
        assert r["isPermanent"] is True
        assert r["tableId"] == 0
    # Vérifie les 3 dispositifs aller (s4->s2->s5) et 3 retour (s5->s2->s4)
    assert [r["deviceId"] for r in rules[:3]] == [
        "of:0000000000000004",
        "of:0000000000000002",
        "of:0000000000000005",
    ]
    assert [r["treatment"]["instructions"][0]["port"] for r in rules[:3]] == ["3", "3", "1"]
    assert [r["deviceId"] for r in rules[3:]] == [
        "of:0000000000000005",
        "of:0000000000000002",
        "of:0000000000000004",
    ]
    assert [r["treatment"]["instructions"][0]["port"] for r in rules[3:]] == ["3", "2", "1"]
    print("[OK] Test 6 : 6 règles aller/retour IPv4 /32 exactes (ports et priorités vérifiés).")

    # 7. Refus si compteur non renouvelé (durationSec inchangé)
    same_time = copy.deepcopy(stats["first"])
    try:
        measure_rates(stats["first"], same_time)
        raise AssertionError("Aurait dû refuser durationSec inchangé")
    except ValueError as err:
        print(f"[OK] Test 7 : refus compteur non renouvelé ({err}).")

    # 8. Refus si compteur bytesSent réinitialisé
    reset_bytes = copy.deepcopy(stats["second"])
    reset_bytes["statistics"][0]["ports"][2]["bytesSent"] = 500  # < 1000
    try:
        measure_rates(stats["first"], reset_bytes)
        raise AssertionError("Aurait dû refuser bytesSent réinitialisé")
    except ValueError as err:
        print(f"[OK] Test 8 : refus compteur réinitialisé ({err}).")

    # 9. Exclusion d'un lien indisponible (ex. lien s1->s5 INACTIVE)
    degraded_links = copy.deepcopy(liens)
    for l in degraded_links["links"]:
        if l["src"]["device"] == SPINE_1 and l["dst"]["device"] == "of:0000000000000005":
            l["state"] = "INACTIVE"
    paths_degraded = discover_paths(degraded_links, "h2", "h3")
    assert len(paths_degraded) == 1 and paths_degraded[0]["spine"] == SPINE_2
    print("[OK] Test 9 : lien indisponible correctement exclu (seul Spine 2 retenu).")

    # 10. Refus dynamique si mesure indispensable manquante
    incomplete_rates = dict(rates)
    del incomplete_rates[(SPINE_2, 3)]
    try:
        select_path(paths_h2_h3, incomplete_rates, mode="dynamic")
        raise AssertionError("Aurait dû refuser mesure manquante")
    except ValueError as err:
        print(f"[OK] Test 10 : refus mesure indispensable manquante ({err}).")

    print("\nTOUS LES TESTS HORS-LIGNE (10/10) SONT PASSÉS AVEC SUCCÈS !")


if __name__ == "__main__":
    main()
