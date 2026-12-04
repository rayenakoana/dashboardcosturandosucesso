"""Stage a minimal frontend media integration. No build/deploy, DB or production access."""
import argparse, pathlib, hashlib, shutil, datetime, sys
p=argparse.ArgumentParser()
p.add_argument("--root",required=True)
p.add_argument("--apply",action="store_true")
a=p.parse_args()
root=pathlib.Path(a.root).resolve()
if root!=pathlib.Path("/home/ubuntu/csdash-integracao-teste"):
    sys.exit("Destino nao autorizado")
here=pathlib.Path(__file__).resolve().parent
target=root/"src/components/MetaAdsCriativosCS.tsx"
text=target.read_text()
old=text
def replace(before,after):
    global text
    if text.count(before)!=1:sys.exit("Ancora ausente ou ambigua: "+before[:90])
    text=text.replace(before,after,1)
replace('import { Image, Info, Search, ArrowLeft } from "lucide-react";','import { Info, Search, ArrowLeft } from "lucide-react";\nimport { useMetaCreativeMedia, isCreativeAccount, creativeFormat, CreativeCover, CreativeMediaDetail } from "@/components/MetaCreativeMediaV1";')
replace('const isReady=!query.isLoading&&!query.isError&&integrity;','''const isReady=!query.isLoading&&!query.isError&&integrity;
 const eligibleVisible=visible.filter(a=>isCreativeAccount(a.rows[0]?.ad_account_id));
 const covers=useMetaCreativeMedia("covers",eligibleVisible.map(a=>a.id),isReady);
 const coverById=new Map((covers.isError?[]:covers.data?.items??[]).map(a=>[a.ad_id,a]));
 const activeEligible=!!active&&isCreativeAccount(active.rows[0]?.ad_account_id);
 const detail=useMetaCreativeMedia("detail",active&&activeEligible?[active.id]:[],isReady&&activeEligible);''')
replace('<span className="cs-cr-tag">Acervo em integração</span>','<span className="cs-cr-tag">Acervo parcial</span>')
replace('Formato, retenção, fadiga e abordagem criativa aguardam integração complementar.','Formato e métricas complementares disponíveis no detalhe quando homologados. Fadiga e abordagem criativa ainda não validadas.')
replace('<span className="cs-cr-cover"><Image size={18}/><small>Sem capa</small></span>','<CreativeCover item={isCreativeAccount(a.rows[0]?.ad_account_id)?coverById.get(a.id):undefined} loading={isCreativeAccount(a.rows[0]?.ad_account_id)&&covers.isFetching&&!covers.data} error={isCreativeAccount(a.rows[0]?.ad_account_id)&&covers.isError}/>')
replace('· formato não coletado</small>','· {creativeFormat(isCreativeAccount(a.rows[0]?.ad_account_id)?coverById.get(a.id):undefined)}</small>')
replace('{groups.map(g=>','''{covers.isError?<p className="cs-cr-note" role="alert">Não foi possível carregar as capas. <button type="button" onClick={()=>void covers.refetch()}>Tentar novamente</button></p>:covers.data&&<p className="cs-cr-note">{br(coverById.size)} anúncios com capa entre {br(visible.length)} exibidos nesta página. Acervo parcial; ausência de capa não exclui o anúncio dos indicadores.</p>}
 {groups.map(g=>''')
replace('<h3>Evolução diária de leads Meta</h3>','{activeEligible&&<CreativeMediaDetail query={detail} from={period.from} to={period.to}/>}<h3>Evolução diária de leads Meta</h3>')
extras={root/"src/components/MetaCreativeMediaV1.tsx":here/"MetaCreativeMediaV1.tsx",root/"src/styles/csMetaCreativeMediaV1.css":here/"csMetaCreativeMediaV1.css"}
for dest,source in extras.items():
    if dest.exists() or not source.is_file():sys.exit("Arquivo existente ou fonte ausente: "+str(dest))
print("Ancora e arquivos validados:",target)
print("SHA256 original:",hashlib.sha256(old.encode()).hexdigest())
if not a.apply:
    print("DRY RUN: nenhuma alteracao");sys.exit(0)
backup=here/("backup-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
backup.mkdir(mode=0o700)
shutil.copy2(target,backup/target.name)
created=[]
try:
    for dest,source in extras.items():
        with dest.open("x") as f:f.write(source.read_text())
        created.append(dest)
    temp=target.with_suffix(".tsx.media-v1-tmp")
    with temp.open("x") as f:f.write(text)
    temp.chmod(target.stat().st_mode & 0o777)
    temp.replace(target)
except BaseException:
    for dest in created:dest.unlink(missing_ok=True)
    raise
print("Patch aplicado somente em integracao. Backup:",backup)
print("Nenhum build ou deploy executado.")
