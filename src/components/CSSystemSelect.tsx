import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
type Option = {value:string;label:string};
type Props = {id?:string;ariaLabel:string;value:string;onChange:(value:string)=>void;options:Option[];disabled?:boolean;className?:string};
export function CSSystemSelect({id,ariaLabel,value,onChange,options,disabled,className}:Props){
 const encode=(v:string)=>"cs-option:"+v;
 return <Select value={encode(value)} onValueChange={v=>onChange(v.slice("cs-option:".length))} disabled={disabled}>
  <SelectTrigger id={id} aria-label={ariaLabel} className={["cs-system-select-trigger",className].filter(Boolean).join(" ")}><SelectValue placeholder="Selecionar"/></SelectTrigger>
  <SelectContent position="popper" align="start" collisionPadding={12} className="cs-system-select-menu">{options.map(o=><SelectItem key={o.value} value={encode(o.value)}>{o.label}</SelectItem>)}</SelectContent>
 </Select>;
}
