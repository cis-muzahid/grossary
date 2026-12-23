import {useEffect,useRef,useState} from 'react';
import type {FormEvent,ReactNode} from 'react';
import {Link,useLocation,useNavigate,useSearchParams} from 'react-router-dom';
import {api,clearAuth,clearGuestCart,readGuestCart,writeGuestCart,type GuestCartLine} from '../lib/api';
import {StoreAuthDialog,type AuthMode} from './StoreAuthDialog';
import {Icon} from './StoreIcon';

const money=(value:any)=>`₹${Number(value||0).toFixed(2)}`;
const qtyText=(value:any)=>{const n=Number(value||0);return Number.isInteger(n)?String(n):String(Number(n.toFixed(3)));};
const round2=(value:number)=>Math.round((value+Number.EPSILON)*100)/100;

type Product={id:number;name:string;selling_price:string|number;tax_rate:string|number;stock:string|number;image?:string;active?:boolean};
type Cart={items:any[];subtotal:number;tax:number;delivery:number;discount:number;total:number;coupon?:string|null};
const emptyCart:Cart={items:[],subtotal:0,tax:0,delivery:0,discount:0,total:0};

function guestCartSummary(items:any[]):Cart{
  const subtotal=items.reduce((sum,item)=>sum+Number(item.price)*Number(item.quantity),0);
  const tax=items.reduce((sum,item)=>sum+Number(item.price)*Number(item.quantity)*Number(item.tax_rate||0)/100,0);
  const delivery=!items.length||subtotal>=500?0:40;
  return {...emptyCart,items,subtotal:round2(subtotal),tax:round2(tax),delivery,discount:0,total:round2(subtotal+tax+delivery)};
}

function PageHeader({count,loading=false}:{count?:number;loading?:boolean}){
  const navigate=useNavigate();
  const location=useLocation();
  const [open,setOpen]=useState(false);
  const [authed,setAuthed]=useState(()=>Boolean(localStorage.getItem('access')));
  const [name,setName]=useState('Account');
  const [fetchedCount,setFetchedCount]=useState<number|null>(count??null);
  const [search,setSearch]=useState('');
  const [authOpen,setAuthOpen]=useState(false);
  const accountRef=useRef<HTMLDivElement>(null);
  const buttonRef=useRef<HTMLButtonElement>(null);
  const menuRef=useRef<HTMLDivElement>(null);

  useEffect(()=>{if(count!==undefined)setFetchedCount(count);},[count]);
  useEffect(()=>{
    const sync=()=>setAuthed(Boolean(localStorage.getItem('access')));
    window.addEventListener('auth-change',sync);
    return()=>window.removeEventListener('auth-change',sync);
  },[]);
  useEffect(()=>{
    if(!authed){setName('Account');return;}
    let active=true;
    api.get('/shop/profile/').then(response=>{if(active)setName(response.data?.name||'Account');}).catch(()=>{});
    return()=>{active=false;};
  },[authed]);
  useEffect(()=>{
    if(count!==undefined)return;
    let active=true;
    const load=()=>{
      if(!localStorage.getItem('access')){if(active)setFetchedCount(0);return;}
      api.get('/shop/cart/').then(response=>{
        if(active)setFetchedCount((response.data.items||[]).reduce((sum:number,item:any)=>sum+Number(item.quantity),0));
      }).catch(()=>{});
    };
    load();
    window.addEventListener('cart-change',load);
    window.addEventListener('auth-change',load);
    return()=>{active=false;window.removeEventListener('cart-change',load);window.removeEventListener('auth-change',load);};
  },[count]);
  useEffect(()=>{
    if(!open)return;
    const closeOnPointer=(event:PointerEvent)=>{if(!accountRef.current?.contains(event.target as Node))setOpen(false);};
    const closeOnEscape=(event:KeyboardEvent)=>{if(event.key==='Escape'){setOpen(false);buttonRef.current?.focus();}};
    document.addEventListener('pointerdown',closeOnPointer);
    document.addEventListener('keydown',closeOnEscape);
    const frame=window.requestAnimationFrame(()=>menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus());
    return()=>{window.cancelAnimationFrame(frame);document.removeEventListener('pointerdown',closeOnPointer);document.removeEventListener('keydown',closeOnEscape);};
  },[open]);

  const cartCount=fetchedCount;
  const countKnown=cartCount!==null&&!loading;
  const activeFor=(to:string)=>{
    const [toPath,toQuery='']=to.split('?');
    if(toPath!==location.pathname)return false;
    if(toPath==='/account'){
      const currentTab=new URLSearchParams(location.search).get('tab')||'profile';
      const targetTab=new URLSearchParams(toQuery).get('tab')||'profile';
      return currentTab===targetTab;
    }
    return true;
  };
  const menuLink=(to:string,label:string)=><Link role="menuitem" to={to} aria-current={activeFor(to)?'page':undefined} onClick={()=>setOpen(false)}>{label}</Link>;
  const logout=()=>{clearAuth();clearGuestCart();setOpen(false);setAuthed(false);navigate('/shop');};
  const submitSearch=(event:FormEvent<HTMLFormElement>)=>{event.preventDefault();const query=search.trim();navigate(query?`/shop?search=${encodeURIComponent(query)}`:'/shop');};

  return <>
    <header className="store-header">
      <div className="store-header-row customer-portal-row">
        <Link to="/shop" className="store-brand"><span className="store-logo" aria-hidden="true">🧺</span><span>GroceryPilot<small>everyday essentials</small></span></Link>
        <div className="store-location"><Icon name="pin"/><div><small>Delivering to</small><b className="location-state">Available at Main Store</b></div></div>
        <form className="store-search" role="search" onSubmit={submitSearch}>
          <Icon name="search"/>
          <input aria-label="Search groceries" type="search" placeholder="Search for milk, rice, snacks…" value={search} onChange={event=>setSearch(event.target.value)}/>
        </form>
        <div className="store-actions">
          <div className="portal-account" ref={accountRef}>
            <button ref={buttonRef} type="button" className="account-button" aria-haspopup={authed?'menu':undefined} aria-expanded={authed?open:undefined} aria-label={authed?`Account menu for ${name}`:'Sign in or create an account'} onClick={()=>{if(authed)setOpen(current=>!current);else setAuthOpen(true);}}>
              <Icon name="user"/><span>{authed?name:'Sign in'}</span>
            </button>
            {authed&&open&&<div ref={menuRef} className="portal-menu" role="menu" aria-label="Account menu">
              <div className="account-menu-head"><small>Signed in as</small><b>{name}</b></div>
              {menuLink('/account?tab=profile','My Profile')}
              {menuLink('/account?tab=orders','My Orders')}
              {menuLink('/wishlist','Wishlist')}
              {menuLink('/account?tab=coupons','Coupons')}
              {menuLink('/account?tab=notifications','Notifications')}
              <button type="button" role="menuitem" className="account-menu-signout" onClick={logout}>Logout</button>
            </div>}
          </div>
          <Link className="cart-button" to="/cart" aria-label={countKnown&&cartCount?`Open cart, ${cartCount} item${cartCount===1?'':'s'}`:'Open cart'}>
            <Icon name="cart"/>
            <span className="cart-button-copy"><b>Cart</b><small>{countKnown?(cartCount?`${cartCount} item${cartCount===1?'':'s'}`:'Empty'):'…'}</small></span>
            {countKnown&&cartCount>0&&<span className="cart-count-badge" aria-hidden="true">{cartCount>99?'99+':cartCount}</span>}
          </Link>
        </div>
      </div>
    </header>
    {authOpen&&<StoreAuthDialog initialMode="signin" reason="Sign in to sync your cart, wishlist and orders." onClose={()=>setAuthOpen(false)} onAuthenticated={()=>{setAuthOpen(false);window.location.reload();}}/>}
  </>;
}

function State({children,error=false,compact=false}:{children:ReactNode;error?:boolean;compact?:boolean}){
  return <div className={`state-panel${compact?' compact':''}${error?' error':''}`} role={error?'alert':undefined}>{children}</div>;
}

function GuardLoading({label}:{label:string}){
  return <><PageHeader loading/><main className="customer-page"><State>{label}</State></main></>;
}

function useCustomerGuard(){
  const nav=useNavigate();
  const [ready,setReady]=useState(false);
  useEffect(()=>{
    let active=true;
    const verify=async()=>{
      if(!localStorage.getItem('access')){nav('/shop');return;}
      try{
        const response=await api.get('/auth/me/');
        if(response.data?.role!=='customer'){clearAuth();nav('/shop');return;}
        if(active)setReady(true);
      }catch{clearAuth();nav('/shop');}
    };
    void verify();
    return()=>{active=false;};
  },[nav]);
  return ready;
}

export function CartPage(){
  const authed=Boolean(localStorage.getItem('access'));
  const [cart,setCart]=useState<Cart>(emptyCart);
  const [guest,setGuest]=useState<GuestCartLine[]>(readGuestCart());
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const [coupon,setCoupon]=useState('');
  const [busyItem,setBusyItem]=useState<number|null>(null);
  const [busyCoupon,setBusyCoupon]=useState(false);
  const [addressId,setAddressId]=useState('');
  const [addresses,setAddresses]=useState<any[]>([]);
  const [editingAddress,setEditingAddress]=useState<number|null>(null);
  const [newAddress,setNewAddress]=useState<any>({label:'Home',recipient_name:'',phone:'',address:'',city:'',state:'',postal_code:'',is_default:false});
  const [savingAddress,setSavingAddress]=useState(false);
  const [order,setOrder]=useState<any>();
  const [checkingOut,setCheckingOut]=useState(false);
  const [authOpen,setAuthOpen]=useState(false);

  const load=async()=>{
    setLoading(true);setError('');
    try{
      if(authed){
        const response=await api.get('/shop/cart/');
        setCart(response.data);
        try{
          const addressesResponse=await api.get('/shop/addresses/');
          const list=addressesResponse.data||[];
          setAddresses(list);
          setAddressId(current=>current||String(list.find((item:any)=>item.is_default)?.id||''));
        }catch{setError('Your cart loaded, but addresses could not be loaded. Retry to select delivery.');}
      }else{
        const catalogResponse=await api.get('/products/',{params:{active:true}});
        const catalog:Product[]=catalogResponse.data.results||catalogResponse.data||[];
        const lines=(await Promise.all(guest.map(async line=>{
          let product=catalog.find(item=>item.id===line.product);
          if(!product){try{product=(await api.get(`/products/${line.product}/`)).data;}catch{return null;}}
          if(!product||product.active===false)return null;
          const quantity=Math.min(line.quantity,Number(product.stock||0));
          if(quantity<=0)return null;
          return {product:product.id,name:product.name,price:product.selling_price,tax_rate:product.tax_rate,quantity,available_stock:product.stock,image:product.image};
        }))).filter(Boolean);
        setCart(guestCartSummary(lines));
      }
    }catch(e:any){setError(e.response?.data?.detail||'Unable to load your cart.');}
    finally{setLoading(false);}
  };
  useEffect(()=>{void load();},[]);

  const count=cart.items.reduce((sum:number,item:any)=>sum+Number(item.quantity),0);
  const update=async(item:any,quantity:number)=>{
    if(busyItem!==null)return;
    setError('');setMessage('');
    if(!authed){
      const next=guest.map(line=>line.product===item.product?{...line,quantity}:line).filter(line=>line.quantity>0);
      writeGuestCart(next);setGuest(next);
      setCart(current=>guestCartSummary(current.items.map(line=>line.product===item.product?{...line,quantity}:line).filter(line=>line.quantity>0)));
      return;
    }
    setBusyItem(item.product);
    try{
      const response=await api.put(`/shop/cart/items/${item.product}/`,{quantity});
      setCart(response.data);
      window.dispatchEvent(new Event('cart-change'));
    }catch(e:any){setError(e.response?.data?.detail||'That quantity is not available.');}
    finally{setBusyItem(null);}
  };
  const applyCoupon=async()=>{
    if(!authed){setAuthOpen(true);return;}
    if(busyCoupon)return;
    setBusyCoupon(true);setError('');setMessage('');
    try{
      const response=await api.post('/shop/cart/coupon/',{code:coupon});
      setCart(response.data);setCoupon('');setMessage('Coupon applied.');
      window.dispatchEvent(new Event('cart-change'));
    }catch(e:any){setError(e.response?.data?.detail||'Coupon could not be applied.');}
    finally{setBusyCoupon(false);}
  };
  const removeCoupon=async()=>{
    if(busyCoupon)return;
    setBusyCoupon(true);setError('');setMessage('');
    try{
      const response=await api.delete('/shop/cart/coupon/');
      setCart(response.data);setMessage('Coupon removed.');
    }catch(e:any){setError(e.response?.data?.detail||'Coupon could not be removed.');}
    finally{setBusyCoupon(false);}
  };
  const resetAddressForm=()=>{
    setEditingAddress(null);
    setNewAddress({label:'Home',recipient_name:'',phone:'',address:'',city:'',state:'',postal_code:'',is_default:false});
  };
  const saveAddress=async()=>{
    if(savingAddress)return;
    setSavingAddress(true);setError('');setMessage('');
    try{
      const response=editingAddress?await api.patch(`/shop/addresses/${editingAddress}/`,newAddress):await api.post('/shop/addresses/',newAddress);
      setAddresses(current=>editingAddress?current.map(item=>item.id===editingAddress?response.data:item):[response.data,...current]);
      setAddressId(String(response.data.id));
      setMessage(editingAddress?'Address updated.':'Address saved.');
      resetAddressForm();
    }catch(e:any){setError(e.response?.data?.detail||'Address could not be saved.');}
    finally{setSavingAddress(false);}
  };
  const checkout=async()=>{
    if(!authed){setAuthOpen(true);return;}
    if(!addressId){setError('Select or add a delivery address before payment.');return;}
    if(checkingOut)return;
    setCheckingOut(true);setError('');setMessage('');
    try{
      const response=await api.post('/shop/checkout/',{idempotency_key:crypto.randomUUID(),address_id:Number(addressId),payment_method_id:undefined});
      setOrder(response.data);setCart(emptyCart);
      window.dispatchEvent(new Event('cart-change'));
    }catch(e:any){setError(e.response?.data?.detail||'Checkout failed. Your cart is still safe.');}
    finally{setCheckingOut(false);}
  };

  if(loading)return <><PageHeader count={count} loading/><main className="customer-page"><State>Loading your cart…</State></main></>;
  if(error&&!cart.items.length)return <><PageHeader count={count}/><main className="customer-page"><State error><h2>We couldn’t load your cart</h2><p>{error}</p><button type="button" className="primary-action" onClick={()=>void load()}>Retry</button></State></main></>;
  if(order)return <><PageHeader count={0}/><main className="customer-page"><State><span className="state-emoji" aria-hidden="true">✓</span><h1>Order confirmed</h1><p>Your order <b>{order.order_number}</b> is confirmed.</p><Link className="primary-action" to="/shop">Continue shopping</Link></State></main></>;

  return <><PageHeader count={count}/><main className="customer-page">
    <div className="customer-page-title">
      <div><span className="store-eyebrow">Your basket</span><h1>Cart</h1></div>
      <Link className="secondary-action" to="/shop">Continue shopping</Link>
    </div>
    {error&&<State error compact><p>{error}</p></State>}
    {message&&<div className="inline-success" role="status">{message}</div>}
    {!cart.items.length?<State><span className="state-emoji" aria-hidden="true">🧺</span><h2>Your cart is empty</h2><p>Add a few essentials and they will stay here through refresh.</p><Link className="primary-action" to="/shop">Browse products</Link></State>:<div className="customer-columns">
      <section className="customer-card" aria-labelledby="cart-items-title">
        <h2 id="cart-items-title">Items</h2>
        {cart.items.map((item:any)=><div className="customer-cart-line" key={item.product}>
          <div><b>{item.name}</b><small>{money(item.price)} each · {qtyText(item.available_stock)} available</small></div>
          <div className="cart-controls" role="group" aria-label={`Quantity for ${item.name}`}>
            <button type="button" disabled={busyItem===item.product} onClick={()=>void update(item,Math.max(0,Number(item.quantity)-1))} aria-label={`Remove one ${item.name}`}>−</button>
            <output aria-live="polite" aria-label={`${item.quantity} in cart`}>{qtyText(item.quantity)}</output>
            <button type="button" disabled={busyItem===item.product} onClick={()=>void update(item,Math.min(Number(item.available_stock),Number(item.quantity)+1))} aria-label={`Add one more ${item.name}`}>+</button>
            <button type="button" className="link-button" disabled={busyItem===item.product} onClick={()=>void update(item,0)}>Remove</button>
          </div>
        </div>)}
        <div className="coupon-row">
          <input aria-label="Coupon code" value={coupon} onChange={event=>setCoupon(event.target.value)} placeholder="Coupon code"/>
          <button type="button" className="secondary-action" disabled={busyCoupon||!coupon.trim()} onClick={()=>void applyCoupon()}>{busyCoupon?'Applying…':'Apply'}</button>
          {cart.coupon&&<button type="button" className="link-button" disabled={busyCoupon} onClick={()=>void removeCoupon()}>Remove {cart.coupon}</button>}
        </div>
      </section>
      <section className="customer-card order-summary" aria-labelledby="order-summary-title">
        <h2 id="order-summary-title">Summary</h2>
        <p><span>Subtotal</span><b>{money(cart.subtotal)}</b></p>
        <p><span>Taxes</span><b>{money(cart.tax)}</b></p>
        <p><span>Delivery</span><b>{cart.delivery?money(cart.delivery):'Free'}</b></p>
        <p><span>Discount</span><b>−{money(cart.discount)}</b></p>
        <hr/>
        <p className="grand-total"><span>Total</span><b>{money(cart.total)}</b></p>
        <h3>Delivery address</h3>
        {authed?addresses.map(address=><div key={address.id}>
          <label className="address-choice"><input type="radio" name="address" checked={addressId===String(address.id)} onChange={()=>setAddressId(String(address.id))}/><span><b>{address.label}{address.is_default?' · Default':''}</b><small>{address.address}, {address.city}</small></span></label>
          <button type="button" className="link-button" onClick={()=>{setEditingAddress(address.id);setNewAddress({...address});setError('');}}>Edit</button>
        </div>):<p>Sign in during checkout to add an address.</p>}
        {authed&&<div className="compact-address">
          <input aria-label="Address label" placeholder="Address label" value={newAddress.label} onChange={event=>setNewAddress({...newAddress,label:event.target.value})}/>
          <input aria-label="Recipient name" autoComplete="name" placeholder="Recipient name" value={newAddress.recipient_name} onChange={event=>setNewAddress({...newAddress,recipient_name:event.target.value})}/>
          <input aria-label="Phone" autoComplete="tel" placeholder="Phone" value={newAddress.phone} onChange={event=>setNewAddress({...newAddress,phone:event.target.value})}/>
          <input aria-label="Address" autoComplete="street-address" placeholder="Address" value={newAddress.address} onChange={event=>setNewAddress({...newAddress,address:event.target.value})}/>
          <input aria-label="City" autoComplete="address-level2" placeholder="City" value={newAddress.city} onChange={event=>setNewAddress({...newAddress,city:event.target.value})}/>
          <input aria-label="State" autoComplete="address-level1" placeholder="State" value={newAddress.state} onChange={event=>setNewAddress({...newAddress,state:event.target.value})}/>
          <input aria-label="Postal code" autoComplete="postal-code" placeholder="Postal code" value={newAddress.postal_code} onChange={event=>setNewAddress({...newAddress,postal_code:event.target.value})}/>
          <div className="address-form-actions">
            <button type="button" className="link-button" disabled={savingAddress} onClick={()=>void saveAddress()}>{savingAddress?'Saving…':editingAddress?'Save address':'Add address'}</button>
            {editingAddress&&<button type="button" className="link-button" disabled={savingAddress} onClick={resetAddressForm}>Cancel</button>}
          </div>
        </div>}
        <button type="button" className="checkout-button" disabled={checkingOut} onClick={()=>void checkout()}>{checkingOut?'Placing order…':'Checkout → Payment'}</button>
      </section>
    </div>}
  </main>
  {authOpen&&<StoreAuthDialog initialMode={'signin' as AuthMode} reason="Sign in to continue to checkout. Your cart will be merged safely." onClose={()=>setAuthOpen(false)} onAuthenticated={()=>{setAuthOpen(false);window.location.reload();}}/>}
  </>;
}

export function WishlistPage(){
  const ready=useCustomerGuard();
  const [items,setItems]=useState<any[]>([]);
  const [loading,setLoading]=useState(true);
  const [loadError,setLoadError]=useState('');
  const [actionError,setActionError]=useState('');
  const [actionMessage,setActionMessage]=useState('');
  const [busy,setBusy]=useState<number|null>(null);

  const load=async()=>{
    setLoading(true);setLoadError('');setActionError('');setActionMessage('');
    try{setItems((await api.get('/shop/wishlist/')).data||[]);}
    catch(e:any){setLoadError(e.response?.data?.detail||'Unable to load your wishlist.');}
    finally{setLoading(false);}
  };
  useEffect(()=>{if(ready)void load();},[ready]);

  const move=async(item:any)=>{
    if(busy!==null)return;
    setBusy(item.product);setActionError('');setActionMessage('');
    try{
      const cartResponse=await api.get('/shop/cart/');
      const existing=(cartResponse.data.items||[]).find((line:any)=>Number(line.product)===Number(item.product));
      const quantity=Number(existing?.quantity||0)+1;
      await api.put(`/shop/cart/items/${item.product}/`,{quantity});
      await api.delete(`/shop/wishlist/${item.product}/`);
      setItems(current=>current.filter(entry=>entry.product!==item.product));
      setActionMessage(`${item.name} moved to your cart.`);
      window.dispatchEvent(new Event('cart-change'));
    }catch(e:any){setActionError(e.response?.data?.detail||'Could not move this item to your cart.');}
    finally{setBusy(null);}
  };
  const remove=async(item:any)=>{
    if(busy!==null)return;
    setBusy(item.product);setActionError('');setActionMessage('');
    try{
      await api.delete(`/shop/wishlist/${item.product}/`);
      setItems(current=>current.filter(entry=>entry.product!==item.product));
      setActionMessage(`${item.name} removed from your wishlist.`);
    }catch(e:any){setActionError(e.response?.data?.detail||'Could not remove this item.');}
    finally{setBusy(null);}
  };
  if(!ready)return <GuardLoading label="Checking your account…"/>;

  return <><PageHeader/><main className="customer-page">
    <div className="customer-page-title">
      <div><span className="store-eyebrow">Saved for later</span><h1>Wishlist <span className="count-pill">{items.length}</span></h1></div>
      <Link className="secondary-action" to="/shop">Continue shopping</Link>
    </div>
    {loading?<State>Loading your wishlist…</State>:loadError?<State error><h2>Wishlist unavailable</h2><p>{loadError}</p><button type="button" className="primary-action" onClick={()=>void load()}>Retry</button></State>:!items.length?<State><span className="state-emoji" aria-hidden="true">♡</span><h2>Your wishlist is empty</h2><p>Save products while browsing and come back when you’re ready.</p><Link className="primary-action" to="/shop">Browse products</Link></State>:<>
      {actionError&&<State error compact><p>{actionError}</p></State>}
      {actionMessage&&<div className="inline-success" role="status">{actionMessage}</div>}
      <section className="wishlist-shell" aria-label="Saved products">
        <div className="wishlist-toolbar"><b>{items.length} saved {items.length===1?'item':'items'}</b><span>Keep favourites close</span></div>
        <div className="wishlist-list">{items.map(item=><article className="wishlist-row" key={item.product}>
          <div className="wishlist-media">{item.image?<img src={item.image} alt=""/>:<span aria-hidden="true">♡</span>}</div>
          <div className="wishlist-details">
            <span className="store-eyebrow">Saved product</span>
            <h2>{item.name}</h2>
            <p className="wishlist-price">{money(item.price)}</p>
            <span className={Number(item.stock)>0?'stock-in':'stock-out'}>{Number(item.stock)>0?'In stock':'Currently unavailable'}</span>
          </div>
          <div className="wishlist-actions">
            <button type="button" className="primary-action" disabled={busy===item.product||Number(item.stock)<=0} onClick={()=>void move(item)}>{busy===item.product?'Moving…':'Move to cart'}</button>
            <button type="button" className="link-button" disabled={busy===item.product} onClick={()=>void remove(item)}>Remove</button>
          </div>
        </article>)}</div>
      </section>
    </>}
  </main></>;
}

const ACCOUNT_TABS:[string,string][]=[
  ['profile','Profile'],['addresses','Addresses'],['orders','Orders'],['wishlist','Wishlist'],
  ['payments','Payments'],['coupons','Coupons'],['notifications','Notifications'],['settings','Settings'],
];

export function AccountPage(){
  const ready=useCustomerGuard();
  const [params,setParams]=useSearchParams();
  const [profile,setProfile]=useState<any>();
  const [orders,setOrders]=useState<any[]>([]);
  const [payments,setPayments]=useState<any[]>([]);
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);
  const requestedTab=params.get('tab')||'profile';
  const tab=ACCOUNT_TABS.some(([id])=>id===requestedTab)?requestedTab:'profile';

  const load=async()=>{
    setLoading(true);setError('');
    const [profileResult,ordersResult,paymentsResult]=await Promise.allSettled([
      api.get('/shop/profile/'),api.get('/shop/orders/'),api.get('/shop/payment-methods/'),
    ]);
    if(profileResult.status==='fulfilled')setProfile(profileResult.value.data);
    if(ordersResult.status==='fulfilled')setOrders(ordersResult.value.data||[]);
    if(paymentsResult.status==='fulfilled')setPayments(paymentsResult.value.data||[]);
    const failed=[profileResult,ordersResult,paymentsResult].filter(result=>result.status==='rejected').length;
    if(failed)setError(failed===3?'Unable to load your account right now.':'Some account details could not be loaded. Retry to refresh them.');
    setLoading(false);
  };
  useEffect(()=>{if(ready)void load();},[ready]);
  if(!ready)return <GuardLoading label="Checking your account…"/>;
  if(loading)return <><PageHeader loading/><main className="customer-page"><State>Loading your account…</State></main></>;

  return <><PageHeader/><main className="customer-page">
    <div className="customer-page-title"><div><span className="store-eyebrow">Customer account</span><h1>Account</h1></div></div>
    {error&&<State error compact><p>{error}</p><button type="button" className="primary-action" onClick={()=>void load()}>Retry</button></State>}
    <div className="account-layout">
      <nav className="account-tabs" aria-label="Account sections">
        {ACCOUNT_TABS.map(([id,label])=><button type="button" className={tab===id?'active':''} aria-current={tab===id?'page':undefined} onClick={()=>setParams({tab:id},{replace:true})} key={id}>{label}</button>)}
      </nav>
      <section className="customer-card account-content">
        {tab==='profile'&&<ProfilePanel profile={profile}/>}
        {tab==='addresses'&&<AddressesPanel/>}
        {tab==='orders'&&<OrdersPanel orders={orders}/>}
        {tab==='wishlist'&&<><h2>Wishlist</h2><div className="account-empty"><span aria-hidden="true">♡</span><h3>Your saved products</h3><p>Open your wishlist to move saved items to your cart.</p><Link className="primary-action" to="/wishlist">Open wishlist</Link></div></>}
        {tab==='payments'&&<PaymentsPanel payments={payments} onChange={setPayments}/>}
        {tab==='coupons'&&<CouponsPanel/>}
        {tab==='notifications'&&<NotificationsPanel/>}
        {tab==='settings'&&<><h2>Account settings</h2><p className="account-note">Manage your saved preferences securely. Passwords and raw payment credentials are never stored here.</p><div className="account-empty"><span aria-hidden="true">⚙</span><h3>Your account is protected</h3><p>Only provider tokens are stored for payment preferences, and sessions can be ended at any time from the account menu.</p></div></>}
      </section>
    </div>
  </main></>;
}

function ProfilePanel({profile}:{profile:any}){
  if(!profile)return <><h2>Profile</h2><div className="account-empty"><span aria-hidden="true">♙</span><h3>Profile details unavailable</h3><p>Retry loading your account to see your saved details.</p></div></>;
  const initials=String(profile.name||'Customer').split(/\s+/).filter(Boolean).slice(0,2).map(part=>part[0]).join('').toUpperCase();
  return <>
    <div className="account-profile-head"><span className="account-avatar" aria-hidden="true">{initials}</span><div><h2>{profile.name||'Customer'}</h2><p>Customer account</p></div></div>
    <dl className="account-details">
      <div><dt>Name</dt><dd>{profile.name||'Not provided'}</dd></div>
      <div><dt>Email</dt><dd>{profile.email||'No email saved'}</dd></div>
      <div><dt>Mobile</dt><dd>{profile.mobile||'Not provided'}</dd></div>
    </dl>
  </>;
}

function AddressesPanel(){
  const [items,setItems]=useState<any[]>([]);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const load=async()=>{
    setLoading(true);setError('');
    try{setItems((await api.get('/shop/addresses/')).data||[]);}
    catch(e:any){setError(e.response?.data?.detail||'Unable to load your addresses.');}
    finally{setLoading(false);}
  };
  useEffect(()=>{void load();},[]);
  if(loading)return <><h2>Addresses</h2><p className="account-note">Loading your saved addresses…</p></>;
  if(error)return <><h2>Addresses</h2><State error compact><p>{error}</p><button type="button" className="primary-action" onClick={()=>void load()}>Retry</button></State></>;
  return <>
    <h2>Addresses</h2>
    {items.length?<div className="address-list">{items.map(address=><div className="address-card" key={address.id}><div><b>{address.label}{address.is_default&&<span className="address-default">Default</span>}</b><p>{address.recipient_name?`${address.recipient_name} · `:''}{address.address}, {address.city}{address.state?`, ${address.state}`:''} {address.postal_code}</p></div></div>)}</div>:<div className="account-empty"><span aria-hidden="true">⌖</span><h3>No saved addresses yet</h3><p>Add a delivery address during checkout and it will appear here.</p></div>}
    <Link className="primary-action" to="/cart">Manage during checkout</Link>
  </>;
}

function OrdersPanel({orders}:{orders:any[]}){
  const [detail,setDetail]=useState<any>();
  const [loadingId,setLoadingId]=useState<number|null>(null);
  const [error,setError]=useState('');
  const open=async(order:any)=>{
    if(loadingId!==null)return;
    setLoadingId(order.id);setError('');
    try{setDetail((await api.get(`/shop/orders/${order.id}/`)).data);}
    catch(e:any){setError(e.response?.data?.detail||'Unable to load this order.');}
    finally{setLoadingId(null);}
  };
  if(detail)return <>
    <button type="button" className="link-button" onClick={()=>setDetail(null)}>← All orders</button>
    <h2 className="order-detail-title">{detail.order_number}</h2>
    <p className="account-note">{detail.status} · {money(detail.total)}</p>
    {detail.items?.map((item:any)=><div className="order-card" key={item.product}><b>{item.name}</b><span>× {item.quantity} · {money(Number(item.unit_price)*Number(item.quantity))}</span></div>)}
  </>;
  return <>
    <h2>Orders</h2>
    {error&&<State error compact><p>{error}</p></State>}
    {orders.length?<div className="orders-list">{orders.map(order=><button type="button" className="order-card order-card-button" key={order.id} disabled={loadingId===order.id} onClick={()=>void open(order)}><b>{order.order_number}</b><span>{loadingId===order.id?'Loading…':`${order.status} · ${money(order.total)}`}</span></button>)}</div>:<div className="account-empty"><span aria-hidden="true">🧾</span><h3>No orders yet</h3><p>Your completed orders will appear here.</p><Link className="primary-action" to="/shop">Start shopping</Link></div>}
  </>;
}

function PaymentsPanel({payments,onChange}:{payments:any[];onChange:(items:any[])=>void}){
  const [form,setForm]=useState({method_type:'upi',display_name:'',provider_token:'',last4:'',is_default:false});
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const [busy,setBusy]=useState(false);
  const save=async()=>{
    if(busy)return;
    if(!form.provider_token.trim()||!form.display_name.trim()){setError('Add a provider label and token placeholder.');setMessage('');return;}
    setBusy(true);setError('');setMessage('');
    try{
      const response=await api.post('/shop/payment-methods/',form);
      onChange([response.data,...payments]);
      setForm({method_type:'upi',display_name:'',provider_token:'',last4:'',is_default:false});
      setMessage('Payment preference saved.');
    }catch(e:any){setError(e.response?.data?.detail||'Unable to save this payment preference.');}
    finally{setBusy(false);}
  };
  const remove=async(id:number)=>{
    if(busy)return;
    setBusy(true);setError('');setMessage('');
    try{
      await api.delete(`/shop/payment-methods/${id}/`);
      onChange(payments.filter(item=>item.id!==id));
      setMessage('Payment preference removed.');
    }catch(e:any){setError(e.response?.data?.detail||'Unable to remove this payment preference.');}
    finally{setBusy(false);}
  };
  return <>
    <h2>Payment preferences</h2>
    <p className="account-note">Only provider tokens or placeholders are accepted. Never enter card numbers or CVV.</p>
    {error&&<State error compact><p>{error}</p></State>}
    {message&&<div className="inline-success" role="status">{message}</div>}
    {payments.length?<div className="address-list">{payments.map(method=><div className="address-card" key={method.id}><div><b>{method.display_name}</b><p>{method.method_type}{method.last4?` · •••• ${method.last4}`:' · tokenized'}{method.is_default?' · Default':''}</p></div><div className="address-actions"><button type="button" className="link-button danger" disabled={busy} onClick={()=>void remove(method.id)}>Remove</button></div></div>)}</div>:<div className="account-empty"><span aria-hidden="true">▣</span><h3>No saved payment preferences</h3><p>Save a provider token placeholder to speed up future checkouts.</p></div>}
    <div className="compact-address account-form">
      <label><span>Payment type</span><select value={form.method_type} onChange={event=>setForm({...form,method_type:event.target.value})}><option value="upi">UPI</option><option value="card">Card</option><option value="debit_card">Debit card</option><option value="credit_card">Credit card</option><option value="net_banking">Net banking</option></select></label>
      <label><span>Provider label</span><input placeholder="e.g. Personal UPI" value={form.display_name} onChange={event=>setForm({...form,display_name:event.target.value})}/></label>
      <label><span>Provider token / placeholder</span><input placeholder="Never enter a real card number" value={form.provider_token} onChange={event=>setForm({...form,provider_token:event.target.value})}/></label>
      <label className="address-default-check"><input type="checkbox" checked={form.is_default} onChange={event=>setForm({...form,is_default:event.target.checked})}/> Set as default</label>
      <button type="button" className="primary-action" disabled={busy} onClick={()=>void save()}>{busy?'Saving…':'Save preference'}</button>
    </div>
  </>;
}

function CouponsPanel(){
  return <>
    <h2>Coupons</h2>
    <div className="account-empty"><span aria-hidden="true">🏷️</span><h3>No coupons available right now</h3><p>Have a code? Apply it in your cart before checkout.</p><Link className="primary-action" to="/cart">Go to cart</Link></div>
  </>;
}

function NotificationsPanel(){
  return <>
    <h2>Notifications</h2>
    <div className="account-empty"><span aria-hidden="true">🔔</span><h3>You’re all caught up</h3><p>Order updates and account alerts will appear here.</p></div>
  </>;
}
