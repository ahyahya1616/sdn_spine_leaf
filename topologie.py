#!/usr/bin/env python3
"""Mininet : 2 spines, 3 leaves. Exécuter avec sudo /usr/bin/python3."""
import os
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.link import TCLink
from mininet.cli import CLI
from mininet.log import setLogLevel

def main():
    net = Mininet(controller=None, switch=OVSSwitch, link=TCLink, autoStaticArp=True)
    net.addController('c0', controller=RemoteController,
                      ip=os.getenv('ONOS_OF_IP', '127.0.0.1'), port=6653)
    sw = {i: net.addSwitch(f's{i}', dpid=f'{i:016x}', protocols='OpenFlow13', failMode='secure') for i in range(1, 6)}
    for i in range(1, 4):
        h = net.addHost(f'h{i}', ip=f'10.0.0.{i}/24', mac=f'00:00:00:00:00:{i:02x}')
        net.addLink(h, sw[i+2], port1=0, port2=1, bw=100)
        for spine in (1,2):
            net.addLink(sw[spine], sw[i+2], port1=i, port2=spine+1, bw=10, delay='1ms', max_queue_size=100)
    try:
        net.start()
        print('ARP statique ; forwarding réactif OFF ; installer les flux via ONOS avant ping.')
        CLI(net)
    finally:
        net.stop()

if __name__ == '__main__':
    setLogLevel('info')
    main()
