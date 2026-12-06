import argparse
from pathlib import Path
from .pipeline import WORK, do_import


def main():
    parser=argparse.ArgumentParser(description='SciencePDF 4.0 (isolierter Arbeitsbereich)')
    commands=parser.add_subparsers(dest='action',required=True)
    imp=commands.add_parser('import')
    imp.add_argument('pdf',type=Path); imp.add_argument('--pages',default='all')
    imp.add_argument('--dpi',type=int,default=180); imp.add_argument('--alternate',type=int)
    imp.add_argument('--temperature',type=float,default=0); imp.add_argument('--max-tokens',type=int,default=4096)
    imp.add_argument('--crop',action='store_true'); imp.add_argument('--primary-only',action='store_true')
    imp.add_argument('--workspace',type=Path,default=WORK)
    for name in ('serve','export'):
        cmd=commands.add_parser(name); cmd.add_argument('run',type=Path)
        if name=='serve': cmd.add_argument('--port',type=int,default=18764)
        else: cmd.add_argument('target',type=Path)
    args=parser.parse_args()
    if args.action=='import':
        failed,_=do_import(args.pdf,args.pages,args.dpi,args.alternate,args.temperature,args.max_tokens,args.crop,args.workspace,args.primary_only)
        return bool(failed)
    from . import web
    run=args.run.resolve()
    if not run.is_relative_to(WORK.resolve()): parser.error('Run muss unter v4-work liegen')
    if args.action=='serve': web.serve(run,args.port)
    else: web.export(run,args.target.resolve())
    return 0

if __name__=='__main__': raise SystemExit(main())
