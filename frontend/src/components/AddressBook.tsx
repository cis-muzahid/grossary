import {useEffect,useRef,useState,type FormEvent} from 'react';
import {api} from '../lib/api';

type Address={id:number;label:string;recipient_name:string;phone:string;address:string;city:string;state:string;postal_code:string;is_default:boolean};
type Props={onClose:()=>void};
type Fields=Omit<Address,'id'|'is_default'> & {is_default:boolean};

const empty:Fields={label:'',recipient_name:'',phone:'',address:'',city:'',state:'',postal_code:'',is_default:false};

export function AddressBook({onClose}:Props){
  const [addresses,setAddresses]=useState<Address[]>([]);
  const [fields,setFields]=useState<Fields>(empty);
  const [editing,setEditing]=useState<number|null>(null);
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const closeRef=useRef<HTMLButtonElement>(null);

  const load=async()=>{setLoading(true);try{const response=await api.get<Address[]>('/shop/addresses/');setAddresses(response.data||[]);setError('');}catch{setError('We couldn’t load your saved addresses. Try again.');}finally{setLoading(false);}};
  useEffect(()=>{void load();const previous=document.body.style.overflow;document.body.style.overflow='hidden';const frame=requestAnimationFrame(()=>closeRef.current?.focus());const escape=(event:KeyboardEvent)=>{if(event.key==='Escape')onClose();};window.addEventListener('keydown',escape);return()=>{cancelAnimationFrame(frame);window.removeEventListener('keydown',escape);document.body.style.overflow=previous;};},[]);
  const update=(key:keyof Fields,value:string|boolean)=>setFields(current=>({...current,[key]:value}));
  const edit=(address:Address)=>{setEditing(address.id);setFields({label:address.label,recipient_name:address.recipient_name,phone:address.phone,address:address.address,city:address.city,state:address.state,postal_code:address.postal_code,is_default:address.is_default});setError('');};
  const reset=()=>{setEditing(null);setFields(empty);setError('');};
  const save=async(event:FormEvent)=>{event.preventDefault();if(saving)return;setSaving(true);setError('');try{const response=editing?await api.patch<Address>(`/shop/addresses/${editing}/`,fields):await api.post<Address>('/shop/addresses/',fields);setAddresses(current=>editing?current.map(item=>item.id===editing?response.data:item):[response.data,...current.filter(item=>item.id!==response.data.id)]);reset();}catch(error:any){setError(error?.response?.data?.detail||'Please check the address fields and try again.');}finally{setSaving(false);}};
  const remove=async(address:Address)=>{if(!window.confirm(`Delete ${address.label}?`))return;try{await api.delete(`/shop/addresses/${address.id}/`);setAddresses(current=>{const remaining=current.filter(item=>item.id!==address.id);if(address.is_default&&remaining.length){const replacementId=Math.min(...remaining.map(item=>item.id));return remaining.map(item=>({...item,is_default:item.id===replacementId}));}return remaining;});if(editing===address.id)reset();}catch{setError('We couldn’t delete that address. Try again.');}};
  const makeDefault=async(address:Address)=>{try{const response=await api.patch<Address>(`/shop/addresses/${address.id}/`,{is_default:true});setAddresses(current=>current.map(item=>({...item,is_default:item.id===response.data.id})));}catch{setError('We couldn’t change the default address. Try again.');}};
  return <div className="store-auth-overlay address-book-overlay" role="dialog" aria-modal="true" aria-labelledby="address-book-title" onClick={event=>{if(event.target===event.currentTarget)onClose();}}>
    <div className="store-auth-dialog address-book-dialog">
      <button ref={closeRef} type="button" className="store-auth-close icon-button" onClick={onClose} aria-label="Close address book">×</button>
      <div className="store-auth-brand"><span aria-hidden="true">📍</span><div><b>GroceryPilot</b><small>YOUR ADDRESS BOOK</small></div></div>
      <h2 id="address-book-title">Saved addresses</h2>
      <p className="store-auth-description">Manage delivery details for your customer account.</p>
      {error&&<div className="store-auth-error" role="alert" tabIndex={-1}>{error}</div>}
      {loading?<p>Loading saved addresses…</p>:<div className="address-list">{addresses.length?addresses.map(address=><div className="address-card" key={address.id}><div><b>{address.label}</b>{address.is_default&&<span className="address-default">Default</span>}<p>{address.recipient_name} · {address.phone}<br/>{address.address}, {address.city}, {address.state} {address.postal_code}</p></div><div className="address-actions"><button type="button" className="link-button" onClick={()=>edit(address)}>Edit</button>{!address.is_default&&<button type="button" className="link-button" onClick={()=>makeDefault(address)}>Make default</button>}<button type="button" className="link-button danger" onClick={()=>remove(address)}>Delete</button></div></div>):<p className="address-empty">No saved addresses yet.</p>}</div>}
      <form className="store-auth-form address-form" onSubmit={save}>
        <h3>{editing?'Edit address':'Add an address'}</h3>
        <label className="store-auth-field"><span>Label</span><input required value={fields.label} onChange={event=>update('label',event.target.value)} placeholder="Home, Work, Other"/></label>
        <label className="store-auth-field"><span>Recipient name</span><input required value={fields.recipient_name} onChange={event=>update('recipient_name',event.target.value)}/></label>
        <label className="store-auth-field"><span>Phone</span><input required inputMode="tel" value={fields.phone} onChange={event=>update('phone',event.target.value)}/></label>
        <label className="store-auth-field"><span>Full address</span><textarea required value={fields.address} onChange={event=>update('address',event.target.value)}/></label>
        <div className="address-form-grid"><label className="store-auth-field"><span>City</span><input required value={fields.city} onChange={event=>update('city',event.target.value)}/></label><label className="store-auth-field"><span>State</span><input required value={fields.state} onChange={event=>update('state',event.target.value)}/></label><label className="store-auth-field"><span>Postal code</span><input required value={fields.postal_code} onChange={event=>update('postal_code',event.target.value)}/></label></div>
        <label className="address-default-check"><input type="checkbox" checked={fields.is_default} onChange={event=>update('is_default',event.target.checked)}/> Use as default address</label>
        <div className="address-form-actions"><button type="submit" className="store-auth-submit" disabled={saving}>{saving?'Saving…':editing?'Save changes':'Add address'}</button>{editing&&<button type="button" className="store-auth-cancel" onClick={reset}>Cancel edit</button>}</div>
      </form>
    </div>
  </div>;
}
