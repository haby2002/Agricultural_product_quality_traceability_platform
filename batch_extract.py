"""Plan or run a bounded paragraph extraction batch through the local demo.

Default is plan-only. --run makes real cloud calls using the key in the running
Flask service. This script does not read, copy or print any API key.
"""
import argparse
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--role',choices=['s01','course','extended'],default='s01')
    parser.add_argument('--limit',type=int,default=30)
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--output',default='batch-extraction.json')
    args=parser.parse_args()
    if not 1<=args.limit<=50: parser.error('--limit must be 1..50')
    def api(path,body=None):
        req=Request('http://127.0.0.1:5050'+path,json.dumps(body).encode() if body else None,{'Content-Type':'application/json'})
        with urlopen(req,timeout=75) as response:return json.load(response)
    plan=[];page=1
    while len(plan)<args.limit:
        listing=api(f'/api/associations?role={args.role}&page={page}')
        for row in listing['rows']:
            for paragraph in row['paragraph_ids']:
                if len(plan)<args.limit:plan.append(dict(role=args.role,source_id=row['source_id'],paragraph_id=paragraph))
        if page*listing['page_size']>=listing['total']:break
        page+=1
    output={'mode':'real model calls' if args.run else 'plan only; no model calls','planned':len(plan),'results':[],
            'count_unit':'paragraph attempts','counts':{'valid_detection':0,'pending':0,'archive':0,'request_failed':0}}
    if args.run:
        for n,item in enumerate(plan):
            try:
                result=api('/api/extraction/generate',item)
                key='archive' if result['validation']['valid'] and result['candidate'].get('kind')=='archive' else 'valid_detection' if result['validation']['valid'] else 'pending'
                output['counts'][key]+=1; output['results'].append({'input':item,'result':result})
            except HTTPError as error:
                output['counts']['request_failed']+=1
                output['results'].append({'input':item,'http_status':error.code,'error':json.load(error).get('error','request failed')})
                if error.code in (401,403,429,503):
                    output['stopped_early']='连接、额度或权限问题，请处理后重新规划；未继续消耗调用。'
                    break
            except (URLError,TimeoutError,OSError):
                output['counts']['request_failed']+=1
                output['stopped_early']='本地服务或模型连接中断，请检查连接后重新规划。'
                break
            Path(args.output).write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
            print(f'{n+1}/{len(plan)}',flush=True)
            if n+1<len(plan):time.sleep(3.2)
    else: output['plan']=plan
    Path(args.output).write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'mode':output['mode'],'planned':len(plan),'counts':output['counts'],'output':args.output},ensure_ascii=False))


if __name__=='__main__':main()
