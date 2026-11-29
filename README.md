# Atelier 6 — Leaf-Spine SDN

VM Ubuntu ; ONOS 2.7.0 sous Docker ; réseau isolé Mininet.

## Installation (avant les 6 h)
```bash
sudo apt update
sudo apt install -y mininet openvswitch-switch iperf3 python3-venv tcpdump
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Terminal 1 : ONOS
```bash
sudo systemctl start docker
sudo docker start onos
sudo docker ps
curl -u onos:rocks http://127.0.0.1:8181/onos/v1/devices
ssh -o HostKeyAlgorithms=+ssh-rsa -o StrictHostKeyChecking=accept-new -p 8101 onos@127.0.0.1
```
Dans le CLI ONOS :
```text
app activate org.onosproject.openflow
app activate org.onosproject.lldpprovider
app deactivate org.onosproject.fwd
apps -a
```
Mot de passe de laboratoire : rocks si inchangé. Vérifier les apps ; si lldpprovider est déjà actif, ne rien changer. Utiliser une instance dédiée, sans autres applications de forwarding.

## Terminal 2 : Mininet
```bash
sudo mn -c
sudo /usr/bin/python3 topologie.py
```
Dans Mininet, commandes sans le préfixe mininet> : net, links, h1 ip neigh. Les pings échouent avant installation des flux : c'est normal.

## Terminal 3 : application
```bash
source .venv/bin/activate
python traffic_engineering_depart.py
```
Compléter le squelette ou développer votre propre application. Le document Word définit les critères d’acceptation.

Variables optionnelles : ONOS_URL, ONOS_USER, ONOS_PASSWORD (REST) ; ONOS_OF_IP (topologie, à transmettre avec sudo si nécessaire). Ne pas exposer les ports du laboratoire à Internet.
