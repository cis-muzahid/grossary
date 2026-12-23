import {useEffect,useId,useRef,useState,type FormEvent} from 'react';
import {createPortal} from 'react-dom';
import {login,signupCustomer,mergeGuestCart} from '../lib/api';

export type AuthMode='signin'|'signup';
export type AuthResult={mode:AuthMode;displayName:string;mergeError?:string};

type FieldKey='name'|'mobile'|'username'|'password';
type FieldErrors=Partial<Record<FieldKey,string>>;

type Props={
  initialMode:AuthMode;
  reason?:string;
  onClose:()=>void;
  onAuthenticated:(result:AuthResult)=>void;
};

function EyeIcon({off}:{off:boolean}){
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z"/>
    <circle cx="12" cy="12" r="2.8"/>
    {off&&<path d="M4 4l16 16"/>}
  </svg>;
}

export function StoreAuthDialog({initialMode,reason,onClose,onAuthenticated}:Props){
  const baseId=useId();
  const [mode,setMode]=useState<AuthMode>(initialMode);
  const [fields,setFields]=useState({name:'',mobile:'',username:'',password:''});
  const [fieldErrors,setFieldErrors]=useState<FieldErrors>({});
  const [formError,setFormError]=useState('');
  const [submitting,setSubmitting]=useState(false);
  const [showPassword,setShowPassword]=useState(false);
  const dialogRef=useRef<HTMLDivElement>(null);
  const errorRef=useRef<HTMLDivElement>(null);
  const previousFocus=useRef<HTMLElement|null>(null);
  const activeRef=useRef(true);
  const successRef=useRef(false);

  const titleId=`${baseId}-title`;
  const descId=`${baseId}-description`;
  const fieldId=(key:FieldKey)=>`${baseId}-${key}`;
  const errorId=(key:FieldKey)=>`${fieldId(key)}-error`;

  useEffect(()=>{
    activeRef.current=true;
    previousFocus.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
    const root=document.getElementById('root');
    const previousOverflow=document.body.style.overflow;
    document.body.style.overflow='hidden';
    root?.setAttribute('inert','');
    const focusFrame=window.requestAnimationFrame(()=>{
      dialogRef.current?.querySelector<HTMLElement>('input')?.focus();
    });
    return ()=>{
      activeRef.current=false;
      window.cancelAnimationFrame(focusFrame);
      root?.removeAttribute('inert');
      document.body.style.overflow=previousOverflow;
      const target=previousFocus.current;
      if(target&&document.contains(target)&&target.offsetParent!==null)window.requestAnimationFrame(()=>target.focus());
    };
  },[]);

  useEffect(()=>{
    const onKeyDown=(event:KeyboardEvent)=>{
      if(event.key==='Escape'){
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        if(!submitting)onClose();
        return;
      }
      if(event.key!=='Tab')return;
      const dialog=dialogRef.current;
      if(!dialog)return;
      const focusable=Array.from(dialog.querySelectorAll<HTMLElement>('button:not([disabled]),a[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')).filter(item=>item.offsetParent!==null);
      if(!focusable.length){
        event.preventDefault();
        dialog.focus();
        return;
      }
      const first=focusable[0];
      const last=focusable[focusable.length-1];
      if(event.shiftKey&&(document.activeElement===first||!dialog.contains(document.activeElement))){
        event.preventDefault();
        last.focus();
      }else if(!event.shiftKey&&(document.activeElement===last||!dialog.contains(document.activeElement))){
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown',onKeyDown);
    return ()=>document.removeEventListener('keydown',onKeyDown);
  },[onClose,submitting]);

  const setField=(key:FieldKey,value:string)=>{
    setFields(current=>({...current,[key]:value}));
    setFieldErrors(current=>{
      if(!current[key])return current;
      const next={...current};
      delete next[key];
      return next;
    });
    setFormError('');
  };

  const switchMode=(nextMode:AuthMode)=>{
    if(submitting||nextMode===mode)return;
    setMode(nextMode);
    setFieldErrors({});
    setFormError('');
    setShowPassword(false);
    setFields(current=>({...current,password:''}));
    window.requestAnimationFrame(()=>dialogRef.current?.querySelector<HTMLElement>('input')?.focus());
  };

  const validate=()=>{
    const errors:FieldErrors={};
    if(mode==='signup'){
      if(!fields.name.trim())errors.name='Enter your name.';
      const digits=fields.mobile.replace(/\D/g,'');
      if(!fields.mobile.trim())errors.mobile='Enter your mobile number.';
      else if(digits.length<7||digits.length>15)errors.mobile='Enter a mobile number with 7–15 digits.';
    }
    if(!fields.username.trim())errors.username='Enter your username.';
    else if(mode==='signup'&&fields.username.trim().length<3)errors.username='Use at least 3 characters.';
    else if(mode==='signup'&&/\s/.test(fields.username.trim()))errors.username='Usernames cannot contain spaces.';
    if(!fields.password)errors.password='Enter your password.';
    else if(mode==='signup'&&fields.password.length<8)errors.password='Use at least 8 characters.';
    return errors;
  };

  const submit=async(event:FormEvent<HTMLFormElement>)=>{
    event.preventDefault();
    if(submitting)return;
    const errors=validate();
    setFieldErrors(errors);
    if(Object.keys(errors).length){
      setFormError('Check the highlighted fields and try again.');
      const firstKey=Object.keys(errors)[0] as FieldKey;
      window.requestAnimationFrame(()=>document.getElementById(fieldId(firstKey))?.focus());
      return;
    }
    setSubmitting(true);
    setFormError('');
    try{
      if(mode==='signin'){
        await login(fields.username.trim(),fields.password);
        let mergeError='';try{await mergeGuestCart();}catch{mergeError='Signed in, but your saved cart could not be merged. It is still saved on this device.';}
        if(!activeRef.current)return;
        successRef.current=true;
        onAuthenticated({mode,displayName:fields.username.trim(),mergeError});
      }else{
        const data=await signupCustomer({name:fields.name.trim(),mobile:fields.mobile.trim(),username:fields.username.trim(),password:fields.password});
        let mergeError='';try{await mergeGuestCart();}catch{mergeError='Account created, but your saved cart could not be merged. It is still saved on this device.';}
        if(!activeRef.current)return;
        successRef.current=true;
        onAuthenticated({mode,displayName:String(data?.customer?.name||fields.name.trim()),mergeError});
      }
    }catch(error:any){
      if(!activeRef.current)return;
      const status=error?.response?.status;
      const detail=error?.response?.data?.detail;
      let message=typeof detail==='string'?detail:'';
      if(mode==='signin'){
        if(status===401)message='That username and password don’t match. Try again.';
        else if(status===429)message='Too many attempts. Wait a moment and try again.';
        else if(!error?.response)message='We couldn’t reach the store. Check your connection and try again.';
        else if(!message)message='We couldn’t sign you in. Please try again.';
      }else{
        if(!error?.response)message='We couldn’t reach the store. Check your connection and try again.';
        else if(!message)message='We couldn’t create your account. Please try again.';
      }
      setFormError(message);
      window.requestAnimationFrame(()=>errorRef.current?.focus());
    }finally{
      if(!successRef.current&&activeRef.current)setSubmitting(false);
    }
  };

  const description=reason||(mode==='signin'
    ?'Sign in to check out faster and keep your order history in one place.'
    :'Create an account to check out, track orders and reorder everyday essentials faster.');

  return createPortal(<div className="store-auth-overlay" onMouseDown={event=>{if(!submitting&&event.target===event.currentTarget)onClose();}}>
    <div ref={dialogRef} className="store-auth-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descId} tabIndex={-1}>
      <button type="button" className="icon-button store-auth-close" onClick={onClose} aria-label="Close account dialog" disabled={submitting}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" aria-hidden="true" focusable="false"><path d="m6 6 12 12"/><path d="m18 6-12 12"/></svg>
      </button>

      <div className="store-auth-brand"><span aria-hidden="true">🧺</span><div><b>GroceryPilot</b><small>everyday essentials</small></div></div>
      <h2 id={titleId}>{mode==='signin'?'Welcome back':'Create your account'}</h2>
      <p id={descId} className="store-auth-description">{description}</p>

      <div className="store-auth-switch" role="group" aria-label="Sign in or create an account">
        <button type="button" aria-pressed={mode==='signin'} disabled={submitting} onClick={()=>switchMode('signin')}>Sign in</button>
        <button type="button" aria-pressed={mode==='signup'} disabled={submitting} onClick={()=>switchMode('signup')}>Create account</button>
      </div>

      <form className="store-auth-form" onSubmit={submit} noValidate aria-busy={submitting}>
        {formError&&<div ref={errorRef} className="store-auth-error" role="alert" tabIndex={-1}>{formError}</div>}

        {mode==='signup'&&<label className="store-auth-field" htmlFor={fieldId('name')}>
          <span>Full name</span>
          <input id={fieldId('name')} type="text" autoComplete="name" value={fields.name} onChange={event=>setField('name',event.target.value)} aria-invalid={Boolean(fieldErrors.name)} aria-describedby={fieldErrors.name?errorId('name'):undefined} placeholder="Your name"/>
          {fieldErrors.name&&<small id={errorId('name')} className="store-auth-field-error">{fieldErrors.name}</small>}
        </label>}

        {mode==='signup'&&<label className="store-auth-field" htmlFor={fieldId('mobile')}>
          <span>Mobile number</span>
          <input id={fieldId('mobile')} type="tel" inputMode="tel" autoComplete="tel" value={fields.mobile} onChange={event=>setField('mobile',event.target.value)} aria-invalid={Boolean(fieldErrors.mobile)} aria-describedby={fieldErrors.mobile?errorId('mobile'):undefined} placeholder="e.g. 98765 43210"/>
          {fieldErrors.mobile&&<small id={errorId('mobile')} className="store-auth-field-error">{fieldErrors.mobile}</small>}
        </label>}

        <label className="store-auth-field" htmlFor={fieldId('username')}>
          <span>Username</span>
          <input id={fieldId('username')} type="text" autoComplete="username" autoCapitalize="none" spellCheck={false} value={fields.username} onChange={event=>setField('username',event.target.value)} aria-invalid={Boolean(fieldErrors.username)} aria-describedby={fieldErrors.username?errorId('username'):undefined} placeholder={mode==='signin'?'Your username':'Choose a username'}/>
          {fieldErrors.username&&<small id={errorId('username')} className="store-auth-field-error">{fieldErrors.username}</small>}
        </label>

        <div className="store-auth-field">
          <label htmlFor={fieldId('password')}>Password</label>
          <div className="store-auth-password">
            <input id={fieldId('password')} type={showPassword?'text':'password'} autoComplete={mode==='signin'?'current-password':'new-password'} value={fields.password} onChange={event=>setField('password',event.target.value)} aria-invalid={Boolean(fieldErrors.password)} aria-describedby={fieldErrors.password?errorId('password'):undefined} placeholder={mode==='signin'?'Your password':'At least 8 characters'}/>
            <button type="button" onClick={()=>setShowPassword(current=>!current)} aria-label={showPassword?'Hide password':'Show password'} aria-pressed={showPassword}><EyeIcon off={showPassword}/></button>
          </div>
          {fieldErrors.password&&<small id={errorId('password')} className="store-auth-field-error">{fieldErrors.password}</small>}
        </div>

        <button type="submit" className="store-auth-submit" disabled={submitting}>
          {submitting?(mode==='signin'?'Signing in…':'Creating account…'):(mode==='signin'?'Sign in':'Create account')}
        </button>
      </form>

      <p className="store-auth-privacy">We never save your password in this browser.</p>
      <button type="button" className="store-auth-cancel" onClick={onClose} disabled={submitting}>Continue browsing</button>
    </div>
  </div>,document.body);
}
