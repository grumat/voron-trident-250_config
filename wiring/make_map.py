#!/usr/bin/env python3
"""Octopus v1.1 connection map (A4 landscape PDF). Edit the lists, run again.
usage: make_map.py board.jpg out.pdf"""
import sys
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import FancyBboxPatch
plt.rcParams.update({'font.family':'Helvetica','pdf.fonttype':42})
W,H=2720,1923; OX,OY=500,440           # page units = photo pixels; photo offset
C={'motor':'#1f6fb5','fan':'#c2410c','heat':'#b3261e','sens':'#1b7f4b','comm':'#6b3fa0','free':'#8a8a8a','power':'#7a5b00'}
# kind, connector, use, detail, (photo x,y), (label left x, top y), width
L=[]
def add(k,c,u,d,p,l,w=225): L.append((k,c,u,d,p,l,w))
for i,(c,u,d,px,k) in enumerate([
 ('MOTOR0','B motor (X)','PF13  UART PC4',245,'motor'),('MOTOR1','A motor (Y), right','PG0  UART PD11',387,'motor'),
 ('MOTOR2_1','Z0 front left','PF11  UART PC6',531,'motor'),('MOTOR2_2','free','parallel to 2_1',672,'free'),
 ('MOTOR3','Z1 rear centre','PG4  UART PC7',815,'motor'),('MOTOR4','Z2 front right','PF9  UART PF2',957,'motor'),
 ('MOTOR5','free','',1100,'free'),('MOTOR6','free','',1240,'free'),('MOTOR7','free','',1385,'free')]):
    add(k,c,u,d,(px,38),(255+i*245,190))
for c,u,d,y,ty in [('MOTOR POWER','24 V in','upper GND, lower VM',242,560),('MAIN POWER','24 V in','upper GND, lower 24V',439,760),
                ('BED POWER','24 V in','upper GND, lower VBI',639,960),('BED OUT','free','PA1',835,1160)]:
    add('power' if '24 V' in u else 'free',c,u,d,(85,y),(40,ty),330)
B=[('HE0','Aux heater (tool)','PA2  off by default',250,'heat'),('HE1','Bed SSR','PA3',357,'heat'),('HE2','Case light','PB10',465,'heat'),('HE3','free','PB11',573,'free'),
 ('FAN0','free','PA8',675,'free'),('FAN1','free','PE5',740,'free'),('FAN2','BAY FAN 1','PD12  filter line 1',805,'fan'),
 ('FAN3','BAY FAN 2','PD13  filter line 2',868,'fan'),('FAN4','TMC BLOWER','PD14  filter line 3',932,'fan'),('FAN5','EXHAUST','PD15  filter line 4',998,'fan'),
 ('FAN6','free','always on',1060,'free'),('FAN7','free','always on',1127,'free')]
for i,(c,u,d,px,k) in enumerate(B): add(k,c,u,d,(px,945 if c[0]=='H' else 975),(50+i*220,1600),208)
for k,c,u,d,p,ty in [('comm','USB-C','NanoPC-T4 (host)','PA11 PA12',(1620,232),320),
 ('comm','EXP1','Mini12864 display','PE7 PE9 PE10 PE12 PE13',(1250,420),438),('comm','EXP2','Mini12864 display','SPI1, encoder PB1 PB2',(1350,420),556),
 ('sens','TB','Bed thermistor','PF3',(1110,662),674),('sens','T0','Aux heater sensor','PF4  off by default',(1175,662),792),
 ('sens','T1','Chamber sensor','PF5',(1238,662),910),('sens','T2','TMC heatsink sensor','PF6',(1300,662),1028),
 ('comm','RJ11','CAN to umbilical','PD0 PD1  via JST-XH joint',(1590,815),1146),('sens','DIAG3','Filament sensor','PG11',(1393,843),1264),
 ('free','DIAG2','Z switch, not used','PG10  still plugged in',(1335,843),1382)]:
    add(k,c,u,d,p,(2300,ty),385)
def page():
    f=plt.figure(figsize=(11.693,8.268)); a=f.add_axes([0,0,1,1]); a.set_xlim(0,W); a.set_ylim(H,0); a.axis('off'); return f,a
with PdfPages(sys.argv[2]) as pdf:
    f,a=page()
    a.imshow(plt.imread(sys.argv[1]),extent=(OX,OX+1676,OY+1024,OY),aspect='auto',zorder=1)
    a.set_xlim(0,W); a.set_ylim(H,0)
    a.text(50,75,'Voron Trident 250: BTT Octopus v1.1 connection map',fontsize=17,weight='bold',va='center')
    a.text(50,130,'Fans run through the LC filter board, 25 kHz PWM  |  27 Dec 2026',fontsize=9,color='#444',va='center')
    for k,c,u,d,(px,py),(lx,ly),w in L:
        col=C[k]; h=108; x,y=px+OX,py+OY
        if ly<300: q=(lx+w/2,ly+h)
        elif ly>1500: q=(lx+w/2,ly)
        elif lx<OX: q=(lx+w,ly+h/2)
        else: q=(lx,ly+h/2)
        lw=.9 if k=='free' else 1.7
        a.plot([x,q[0]],[y,q[1]],color='white',lw=lw+1.6,zorder=2,solid_capstyle='round',alpha=.85); a.plot([x,q[0]],[y,q[1]],color=col,lw=lw,zorder=3)
        a.plot(x,y,'o',ms=5 if k=='free' else 7,mfc=col,mec='white',mew=1,zorder=4)
        a.add_patch(FancyBboxPatch((lx,ly),w,h,boxstyle='round,pad=0,rounding_size=12',fc='#f4f4f4' if k=='free' else 'white',ec=col,lw=1 if k=='free' else 1.8,zorder=5))
        t='#666' if k=='free' else 'black'
        a.text(lx+w/2,ly+22,c,ha='center',va='center',fontsize=7.5,weight='bold',color=col,zorder=6)
        a.text(lx+w/2,ly+55,u,ha='center',va='center',fontsize=7.2 if w>210 else 6.4,weight='normal' if k=='free' else 'bold',color=t,zorder=6)
        a.text(lx+w/2,ly+87,d,ha='center',va='center',fontsize=6,color='#444',zorder=6)
    n='Free: T3 (PF7) and DIAG4 to DIAG7.  HE0 and T0 only work with aux-heater.cfg enabled.  Leave DIAG0 and DIAG1 empty: X and Y use those pins for sensorless homing.'
    a.text(50,1765,n,fontsize=8.5,va='center')
    a.text(50,1805,'Fan ports: set the voltage jumper of FAN2 to FAN5 to 24 V. That is the jumper row nearest the fan plugs. Change jumpers only with the power off.',fontsize=8.5,va='center')
    x=50
    for k,n in [('motor','Motors'),('fan','Fans through filter'),('heat','Switched outputs'),('sens','Sensors'),('comm','Display and data'),('power','Power in'),('free','Free / not in config')]:
        a.plot(x+8,1862,'s',ms=8,color=C[k]); a.text(x+30,1862,n,fontsize=8.5,va='center'); x+=70+len(n)*17
    pdf.savefig(f); f.savefig(sys.argv[2][:-4]+'_p1.png',dpi=170); plt.close(f)

    f,a=page()
    def table(x,y,ws,rows,title,rh=46):
        a.text(x,y-28,title,fontsize=12,weight='bold',va='center')
        for i,r in enumerate(rows):
            yy=y+i*rh
            if i==0: a.add_patch(plt.Rectangle((x,yy),sum(ws),rh,fc='#e8edf3',ec='none'))
            a.plot([x,x+sum(ws)],[yy+rh]*2,color='#c8c8c8',lw=.6); xx=x
            for w,t in zip(ws,r): a.text(xx+10,yy+rh/2,t,fontsize=8,va='center',weight='bold' if i==0 else 'normal'); xx+=w
        return y+len(rows)*rh
    a.text(50,75,'Fan rewiring and connection list',fontsize=17,weight='bold',va='center')
    y=table(50,180,[180,170,300,360,330,400,330],[
     ('Filter line','Port','Pin','Fan','Capacitor','Change','Speed old > new'),
     ('1','FAN2','PD12','Bay fan 1 (6020)','220 µF / 50 V','same port','35 % > 50 %'),
     ('2','FAN3','PD13','Bay fan 2 (6020)','220 µF / 50 V','was on FAN1 (PE5)','35 % > 50 %'),
     ('3','FAN4','PD14','TMC blower (4010)','220 µF / 50 V','same port','50 % > 60 %'),
     ('4','FAN5','PD15','Exhaust (6020)','330 µF / 35 V','was on FAN3 (PD13)','min 25 % > 50 %')],'Fans (24 V, 0.1 A each), all at 25 kHz hardware PWM with the filter')
    y2=y+110
    table(50,y2,[340,320,200,430],[('Connector','Used for','Pin','Note'),
     ('MOTOR0','B motor (stepper_x)','PF13','sensorless, DIAG PG6'),('MOTOR1','A motor (stepper_y)','PG0','right; sensorless, DIAG PG9'),
     ('MOTOR2_1','Z0 front left','PF11','MOTOR2_2 (parallel) is empty'),('MOTOR3','Z1 rear centre','PG4',''),('MOTOR4','Z2 front right','PF9',''),
     ('Power inputs','24 V, three pairs','','MOTOR, MAIN and BED linked'),
     ('HE0 + T0','Aux heater (tool)','PA2, PF4','aux-heater.cfg, off by default'),('HE1','Bed SSR','PA3','control side of the SSR'),('HE2','Case light','PB10',''),
     ('TB','Bed thermistor','PF3','Generic 3950'),('T1','Chamber sensor','PF5','Generic 3950'),('T2','TMC heatsink sensor','PF6','warns at 62, pauses at 72 °C'),
     ('DIAG3','Filament sensor','PG11','inverted in the config (!PG11)'),('DIAG2','Z switch, not used','PG10','endstop_z_switch.cfg, off'),('EXP1 + EXP2','Mini12864 display','see page 1',''),
     ('USB-C','NanoPC-T4 (host)','PA11 PA12',''),('RJ11','CAN to toolhead','PD0 PD1','RJ11 > JST-XH joint > umbilical')],'Everything else in the Klipper config')
    a.text(1400,y2-28,'Before switching on',fontsize=12,weight='bold',va='center')
    for i,t in enumerate(['[  ]  Do not home, heat or print until the new fan settings are active','[  ]  Printer off and unplugged','[  ]  FAN5 voltage jumper on 24 V (compare with FAN2 to FAN4)',
      '[  ]  Red to fan connector +: about 0 ohm, all four lines','[  ]  Black to fan connector -: about 11 ohm, all four lines','[  ]  No short between red and black, or between lines',
      '[  ]  Plug polarity matches the Octopus port (pin nearest the jumpers = +24 V)','[  ]  FAN1 empty, cables labelled 2, 3, 4, 5','[  ]  Power on, test one fan at a time, exhaust first']): a.text(1400,y2+28+i*50,t,fontsize=9,va='center')
    a.text(50,1870,'Sources: Klipper config backup in the printer repo, BIGTREETECH Octopus - PIN.pdf (local) and the pinout on GitHub. Speed values are starting points, not measured.',fontsize=7.5,color='#555',va='center')
    pdf.savefig(f); f.savefig(sys.argv[2][:-4]+'_p2.png',dpi=130); plt.close(f)
