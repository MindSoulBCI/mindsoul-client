"""Huiren serial diagnostic only: not a contact-quality pass or model evaluation."""
import argparse,json,sys,time,logging
from pathlib import Path
from bci_py.huiren_adapter import serial_ports,HuirenSerialAdapter

def main(argv=None,root=None):
    root=Path(root) if root else Path.cwd()
    folder=root/'acceptance-results';folder.mkdir(exist_ok=True)
    stamp=time.strftime('%Y%m%d-%H%M%S')
    logging.basicConfig(filename=folder/('huiren-'+stamp+'.log'),level=logging.INFO,encoding='utf-8',format='%(asctime)s %(levelname)s %(name)s %(message)s')
    p=argparse.ArgumentParser();p.add_argument('--list',action='store_true');p.add_argument('--port');p.add_argument('--firmware',choices=['vendor_crc','eegpro_sum'],default='eegpro_sum');p.add_argument('--seconds',type=int,default=10);p.add_argument('--rate',type=int,choices=[250,500,1000],default=1000);p.add_argument('--dtr',action='store_true');p.add_argument('--rts',action='store_true');p.add_argument('--set-rate',action='store_true');args=p.parse_args(argv)
    if args.list:
        print(json.dumps(serial_ports(),ensure_ascii=False,indent=2));return
    if not args.port:p.error('--port is required; never guess the COM port')
    adapter=HuirenSerialAdapter({'serialPort':args.port,'firmware':args.firmware,'samplingRate':args.rate,'rateControl':'set' if args.set_rate else 'keep','serialDtr':args.dtr,'serialRts':args.rts},lambda level,msg:print(level,msg,flush=True))
    result={'device':'慧仁创欣','contactPassed':False,'scope':'串口/协议/有效帧诊断；未进行阻抗或模型验证'}
    try:
        adapter.connect();start=time.monotonic();initial=adapter.status_snapshot()['huiren']['validFrames'];samples=0
        while time.monotonic()-start<args.seconds:
            time.sleep(.1);samples=adapter.status_snapshot()['huiren']['validFrames']-initial
        if not samples:raise RuntimeError('没有新有效帧')
        result.update(status=adapter.status_snapshot(),receivedFrames=samples,result='FRAMES_RECEIVED')
    except Exception as error:result.update(result='FAILED',error=str(error),status=adapter.status_snapshot())
    finally:adapter.close()
    out=folder/('huiren-'+stamp+'.json');out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False,indent=2));print('REPORT:',out)
    if result['result']=='FAILED':raise SystemExit(1)
if __name__=='__main__':main()
