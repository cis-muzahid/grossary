import {useEffect,useMemo,useRef,useState} from 'react';
import type {MouseEvent} from 'react';
import {Link} from 'react-router-dom';
import {useQuery} from '@tanstack/react-query';
import {api,clearAuth,clearGuestCart,readGuestCart,writeGuestCart} from '../lib/api';
import {LocationSelect} from './LocationSelect';
import {StoreAuthDialog,type AuthMode,type AuthResult} from './StoreAuthDialog';
import {AddressBook} from './AddressBook';
import {Icon} from './StoreIcon';

type Product={id:number;name:string;category:number;category_name:string;brand?:string;unit?:string;tax_rate:string|number;selling_price:string|number;stock:string|number;location_stock?:string|number;reorder_level?:string|number;active:boolean;image?:string};
type Category={id:number;name:string;active?:boolean};
type CartLine=Product&{quantity:number};

const money=(value:any)=>`₹${Number(value||0).toFixed(2)}`;
const quantityText=(value:number)=>Number.isInteger(value)?String(value):value.toFixed(2);
const stockOf=(product:Product)=>Number(product.location_stock??product.stock??0);
const unitText=(product:Product)=>{const unit=product.unit||'unit';const labels:Record<string,string>={unit:'each',kg:'per kg',g:'per g',l:'per litre',ml:'per ml'};return labels[unit]||`per ${unit}`;};
const categoryEmoji=(name:string)=>{
  const key=name.toLowerCase();
  if(key.includes('fruit'))return '🍎';
  if(key.includes('vegetable')||key.includes('produce'))return '🥦';
  if(key.includes('dairy'))return '🥛';
  if(key.includes('bakery'))return '🍞';
  if(key.includes('beverage')||key.includes('drink'))return '🧃';
  if(key.includes('snack'))return '🍿';
  if(key.includes('staple'))return '🌾';
  if(key.includes('household')||key.includes('clean'))return '🧼';
  if(key.includes('personal')||key.includes('care'))return '🧴';
  return '🛒';
};
const productEmoji=(product:Product)=>{
  const key=`${product.name} ${product.category_name}`.toLowerCase();
  if(key.includes('milk'))return '🥛';
  if(key.includes('curd')||key.includes('yogurt'))return '🥣';
  if(key.includes('butter')||key.includes('cheese')||key.includes('paneer'))return '🧈';
  if(key.includes('rice')||key.includes('flour')||key.includes('dal')||key.includes('sugar')||key.includes('salt'))return '🌾';
  if(key.includes('tea')||key.includes('coffee'))return '☕';
  if(key.includes('water'))return '💧';
  if(key.includes('juice')||key.includes('cola')||key.includes('soda')||key.includes('drink'))return '🧃';
  if(key.includes('chips')||key.includes('namkeen')||key.includes('popcorn')||key.includes('snack'))return '🍿';
  if(key.includes('chocolate')||key.includes('biscuit'))return '🍪';
  if(key.includes('apple'))return '🍎';
  if(key.includes('banana'))return '🍌';
  if(key.includes('tomato'))return '🍅';
  if(key.includes('onion')||key.includes('potato'))return '🥔';
  if(key.includes('mango'))return '🥭';
  if(key.includes('clean')||key.includes('wash')||key.includes('scrub')||key.includes('garbage'))return '🧼';
  if(key.includes('tissue')||key.includes('foil'))return '🧻';
  return categoryEmoji(product.category_name||'');
};

function QuantityStepper({product,quantity,onStep,busy=false,disabled=false}:{product:Product;quantity:number;onStep:(product:Product,delta:number)=>void;busy?:boolean;disabled?:boolean}){
  return <div className="qty-stepper" role="group" aria-label={`Quantity for ${product.name}`}>
    <button type="button" disabled={busy||disabled} onClick={()=>onStep(product,-1)} aria-label={`Remove one ${product.name}`}><Icon name="minus"/></button>
    <output aria-live="polite" aria-label={`${quantity} in cart`}>{quantityText(quantity)}</output>
    <button type="button" disabled={busy||disabled} onClick={()=>onStep(product,1)} aria-label={`Add one more ${product.name}`}><Icon name="plus"/></button>
  </div>;
}

function ProductCard({product,cartQuantity,onAdd,onStep,onOpen,saved,onWishlist,busy=false,disabled=false}:{product:Product;cartQuantity:number;onAdd:(product:Product)=>void;onStep:(product:Product,delta:number)=>void;onOpen:(product:Product)=>void;saved:boolean;onWishlist:(product:Product)=>void;busy?:boolean;disabled?:boolean}){
  const available=stockOf(product);
  const soldOut=!product.active||available<=0;
  const low=!soldOut&&available<=3;
  return <article className={`product-card${soldOut?' is-sold-out':''}`} aria-busy={busy}>
      <button type="button" className="product-media" onClick={()=>onOpen(product)} aria-label={`View details for ${product.name}`}>
      <span className="product-emoji" aria-hidden="true">{productEmoji(product)}</span>
      <span className="sr-only">{productEmoji(product)} View details for {product.name}</span>
      {product.image&&<img src={product.image} alt="" loading="lazy" decoding="async" onError={event=>{event.currentTarget.style.display='none';}}/>}
      {soldOut?<span className="sold-out-badge">Sold out</span>:low&&<span className="low-badge">Only {quantityText(available)} left</span>}
    </button>
    <div className="product-body"><button type="button" className={`wishlist-heart${saved?' saved':''}`} aria-label={saved?`Remove ${product.name} from wishlist`:`Save ${product.name} to wishlist`} onClick={()=>onWishlist(product)}>{saved?'♥':'♡'}</button>
      <span className="product-unit">{unitText(product)}</span>
      <h3>{product.name}</h3>
      <div className="product-meta"><span>{product.brand||product.category_name}</span><span className={soldOut?'stock-out':'stock-in'}>{soldOut?'Out of stock':`${quantityText(available)} in stock`}</span></div>
      <div className="product-foot">
        <div className="product-price"><b>{money(product.selling_price)}</b><small>incl. {Number(product.tax_rate||0)}% GST</small></div>
         {soldOut?<span className="unavailable-chip">Unavailable</span>:cartQuantity>0?<QuantityStepper product={product} quantity={cartQuantity} onStep={onStep} busy={busy} disabled={disabled}/>:<button type="button" className="add-button" disabled={busy||disabled} onClick={()=>onAdd(product)} aria-label={`Add ${product.name} to cart`}>{busy?'Saving…':'ADD'}</button>}
      </div>
    </div>
  </article>;
}

function SkeletonGrid({count=8}:{count?:number}){
  return <div className="product-grid" aria-hidden="true">{Array.from({length:count}).map((_,index)=><div className="product-card skeleton-card" key={index}><div className="skeleton-media"/><div className="skeleton-line wide"/><div className="skeleton-line"/><div className="skeleton-line short"/></div>)}</div>;
}

export function Shop(){
  const [search,setSearch]=useState(()=>new URLSearchParams(window.location.search).get('search')||'');
  const [debouncedSearch,setDebouncedSearch]=useState(search);
  const [category,setCategory]=useState('');
  const [location,setLocation]=useState('');
  const [cart,setCart]=useState<CartLine[]>(()=>readGuestCart().map(line=>({id:line.product,quantity:line.quantity} as CartLine)));
  const [wishlist,setWishlist]=useState<number[]>([]);
  const [cartLoading,setCartLoading]=useState(false);
  const [cartMutating,setCartMutating]=useState(false);
  const [selected,setSelected]=useState<Product|null>(null);
  const [message,setMessage]=useState('');
  const [notice,setNotice]=useState('');
  const [account,setAccount]=useState(Boolean(localStorage.getItem('access')));
  const [accountName,setAccountName]=useState('');
  const [accountMenuOpen,setAccountMenuOpen]=useState(false);
  const [addressBookOpen,setAddressBookOpen]=useState(false);
  const [orders,setOrders]=useState<any[]>([]);
  const [cartOpen,setCartOpen]=useState(false);
  const [authOpen,setAuthOpen]=useState(false);
  const [authMode,setAuthMode]=useState<AuthMode>('signin');
  const [pendingCheckout,setPendingCheckout]=useState(false);
  const [checkingOut,setCheckingOut]=useState(false);
  const catalogRef=useRef<HTMLDivElement>(null);
  const cartCloseRef=useRef<HTMLButtonElement>(null);
  const cartButtonRef=useRef<HTMLButtonElement>(null);
  const modalCloseRef=useRef<HTMLButtonElement>(null);
  const accountButtonRef=useRef<HTMLButtonElement>(null);
  const accountMenuRef=useRef<HTMLDivElement>(null);
  const accountRef=useRef(account);
  const pendingCheckoutRef=useRef(false);
  const checkoutInFlight=useRef(false);
  const checkoutKeyRef=useRef<string|null>(null);
  const skipServerCartLoadRef=useRef(false);

  useEffect(()=>{
    const timer=window.setTimeout(()=>setDebouncedSearch(search.trim()),250);
    return ()=>window.clearTimeout(timer);
  },[search]);

  const productsQuery=useQuery<Product[]>({
    queryKey:['shop-products',debouncedSearch,category,location],
    queryFn:()=>api.get('/products/',{params:{search:debouncedSearch,active:true,category,location}}).then(response=>response.data.results||response.data),
  });
  const categoriesQuery=useQuery<Category[]>({
    queryKey:['shop-cats'],
    queryFn:()=>api.get('/categories/').then(response=>response.data.results||response.data),
  });

  const loadOrders=async()=>{
    try{const response=await api.get('/shop/orders/');setOrders(response.data);}catch{setOrders([]);}
  };

  useEffect(()=>{accountRef.current=account;},[account]);
  useEffect(()=>{pendingCheckoutRef.current=pendingCheckout;},[pendingCheckout]);

  useEffect(()=>{
    const sync=()=>{
      const hasToken=Boolean(localStorage.getItem('access'));
      if(accountRef.current&&!hasToken){
        setMessage('Your session expired. Sign in again to continue.');
        setCart([]);setWishlist([]);setOrders([]);setAccountName('');setCartMutating(false);setCartLoading(false);
      }
      setAccount(hasToken);
      if(!hasToken){setAccountName('');setOrders([]);}
    };
    window.addEventListener('auth-change',sync);
    return ()=>window.removeEventListener('auth-change',sync);
  },[]);

  useEffect(()=>{
    if(!notice)return;
    const timer=window.setTimeout(()=>setNotice(''),5000);
    return ()=>window.clearTimeout(timer);
  },[notice]);

  useEffect(()=>{
    if(!account)return;
    let cancelled=false;
    (async()=>{
      try{
        const profile=await api.get('/shop/profile/');
        if(!cancelled)setAccountName(profile.data?.name||'');
      }catch(error:any){
        if(error?.response?.status===403){
          try{const me=await api.get('/auth/me/');if(!cancelled)setAccountName(me.data?.username||'');}catch{}
        }
      }
    })();
    return ()=>{cancelled=true;};
  },[account]);

  useEffect(()=>{if(account)loadOrders();else setOrders([]);},[account]);
  useEffect(()=>{if(account)api.get('/shop/wishlist/').then(response=>setWishlist((response.data||[]).map((item:any)=>item.product))).catch(()=>{});},[account]);
  useEffect(()=>{if(!account)writeGuestCart(cart.map(line=>({product:line.id,quantity:line.quantity})));},[cart,account]);
  const serverCartLines=(lines:any[]):CartLine[]=>lines.map(line=>({id:Number(line.product),name:line.name,selling_price:line.price,tax_rate:line.tax_rate,stock:line.available_stock,location_stock:line.available_stock,active:line.active!==false,category:0,category_name:'',quantity:Number(line.quantity)} as Product&{quantity:number}));
  const loadServerCart=async()=>{if(skipServerCartLoadRef.current)return;if(!account&&!localStorage.getItem('access'))return;try{setCartLoading(true);const response=await api.get('/shop/cart/',{params:{location_id:location||undefined}});if(skipServerCartLoadRef.current)return;setCart(serverCartLines(response.data.items||[]));setNotice('');}catch(error:any){setNotice(error?.response?.data?.detail||'Unable to load your server cart. Retry from the cart page.');}finally{setCartLoading(false);}};
  useEffect(()=>{if(account)void loadServerCart();},[account,location]);

  const closeCart=()=>{
    setCartOpen(false);
    window.requestAnimationFrame(()=>cartButtonRef.current?.focus());
  };

  useEffect(()=>{
    if(!cartOpen)return;
    const focusFrame=window.requestAnimationFrame(()=>cartCloseRef.current?.focus());
    const closeOnEscape=(event:KeyboardEvent)=>{if(event.key==='Escape')closeCart();};
    window.addEventListener('keydown',closeOnEscape);
    return ()=>{window.cancelAnimationFrame(focusFrame);window.removeEventListener('keydown',closeOnEscape);};
  },[cartOpen]);

  useEffect(()=>{
    if(!cartOpen&&!selected)return;
    const previous=document.body.style.overflow;
    document.body.style.overflow='hidden';
    return ()=>{document.body.style.overflow=previous;};
  },[cartOpen,selected]);

  useEffect(()=>{
    if(!selected)return;
    modalCloseRef.current?.focus();
    const closeOnEscape=(event:KeyboardEvent)=>{if(event.key==='Escape')setSelected(null);};
    window.addEventListener('keydown',closeOnEscape);
    return ()=>window.removeEventListener('keydown',closeOnEscape);
  },[selected]);

  useEffect(()=>{
    if(!accountMenuOpen)return;
    const closeOnPointer=(event:PointerEvent)=>{if(!accountMenuRef.current?.contains(event.target as Node))setAccountMenuOpen(false);};
    const closeOnEscape=(event:KeyboardEvent)=>{if(event.key==='Escape'){setAccountMenuOpen(false);accountButtonRef.current?.focus();}};
    document.addEventListener('pointerdown',closeOnPointer);
    document.addEventListener('keydown',closeOnEscape);
    const focusFrame=window.requestAnimationFrame(()=>accountMenuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus());
    return ()=>{window.cancelAnimationFrame(focusFrame);document.removeEventListener('pointerdown',closeOnPointer);document.removeEventListener('keydown',closeOnEscape);};
  },[accountMenuOpen]);

  const items=productsQuery.data||[];
  const cartCount=cart.reduce((sum,line)=>sum+line.quantity,0);
  const cartTotal=cart.reduce((sum,line)=>sum+Number(line.selling_price)*line.quantity*(1+Number(line.tax_rate)/100),0);
  const cartSignature=useMemo(()=>cart.map(line=>`${line.id}:${line.quantity}`).join('|'),[cart]);
  useEffect(()=>{checkoutKeyRef.current=null;},[cartSignature]);
  const quantityInCart=(id:number)=>cart.find(line=>line.id===id)?.quantity||0;

  const groups=useMemo(()=>{
    const byCategory=new Map<string,{name:string;categoryId:number;items:Product[]}>();
    items.forEach(product=>{
      const name=product.category_name||'More to explore';
      const group=byCategory.get(name)||{name,categoryId:product.category,items:[]};
      group.items.push(product);
      byCategory.set(name,group);
    });
    const order=new Map((categoriesQuery.data||[]).map((item,index)=>[item.name,index]));
    return Array.from(byCategory.values()).sort((a,b)=>(order.get(a.name)??999)-(order.get(b.name)??999));
  },[items,categoriesQuery.data]);

  const homeView=!debouncedSearch&&!category;
  const heading=category?(categoriesQuery.data||[]).find(item=>String(item.id)===category)?.name||'Products':debouncedSearch?`Results for “${debouncedSearch}”`:'All products';

  const scrollToCatalog=()=>{
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    window.requestAnimationFrame(()=>catalogRef.current?.scrollIntoView({behavior:reduced?'auto':'smooth',block:'start'}));
  };
  const openCategory=(id:number|string)=>{setCategory(String(id));scrollToCatalog();};

  const saveAuthenticatedQuantity=async(product:Product,quantity:number)=>{
    if(cartMutating)return;
    try{setCartMutating(true);setCartLoading(true);const response=await api.put(`/shop/cart/items/${product.id}/`,{quantity,location_id:location||undefined});setCart(serverCartLines(response.data.items||[]));setNotice(`${product.name} ${quantity?'updated in your cart.':'removed from your cart.'}`);}catch(error:any){setNotice(error?.response?.data?.detail||'Unable to update your cart. Please retry.');}finally{setCartMutating(false);setCartLoading(false);}
  };
  const addToCart=(product:Product)=>{
    const available=stockOf(product);
    if(!product.active||available<=0){setNotice(`${product.name} is out of stock at this location.`);return;}
    if(account){if(cartMutating)return;const current=cart.find(line=>line.id===product.id)?.quantity||0;void saveAuthenticatedQuantity(product,Math.min(current+1,available));return;}
    setCart(current=>{
      const existing=current.find(line=>line.id===product.id);
      if(existing)return current.map(line=>line.id===product.id?{...line,quantity:Math.min(line.quantity+1,available)}:line);
      return [...current,{...product,quantity:1}];
    });
    setNotice(`${product.name} added to cart.`);
  };
  const stepQuantity=(product:Product,delta:number)=>{
    const available=stockOf(product);
    const currentLine=cart.find(line=>line.id===product.id);
    if((currentLine?.quantity||0)+delta>available){setNotice(`Only ${quantityText(available)} of ${product.name} available at this location.`);}
    if(account){if(cartMutating)return;const nextQuantity=(currentLine?.quantity||0)+delta;void saveAuthenticatedQuantity(product,Math.max(0,Math.min(nextQuantity,available)));return;}
    setCart(current=>{
      const line=current.find(item=>item.id===product.id);
      const nextQuantity=(line?.quantity||0)+delta;
      if(nextQuantity<=0)return current.filter(item=>item.id!==product.id);
      if(nextQuantity>available)return current;
      return current.map(item=>item.id===product.id?{...item,quantity:nextQuantity}:item);
    });
  };
  const toggleWishlist=async(product:Product)=>{
    if(!account){setNotice('Sign in to save items to your wishlist.');openAuth('signin');return;}
    try{const response=await api.post(`/shop/wishlist/${product.id}/`);setWishlist(current=>response.data.saved?[...current,product.id]:current.filter(id=>id!==product.id));}catch{setNotice('Wishlist is unavailable right now.');}
  };

  const openAuth=(mode:AuthMode,pending=false)=>{
    setAuthMode(mode);
    setPendingCheckout(pending);
    pendingCheckoutRef.current=pending;
    setAuthOpen(true);
    setAccountMenuOpen(false);
  };
  const closeAuth=()=>{
    const wasPending=pendingCheckoutRef.current;
    setAuthOpen(false);
    setPendingCheckout(false);
    pendingCheckoutRef.current=false;
    if(wasPending&&cart.length)setMessage('Sign-in cancelled. Your cart is saved for later.');
  };

  const checkout=async()=>{
    if(!cart.length){skipServerCartLoadRef.current=false;setMessage('Your cart is empty. Add an item before checkout.');return;}
    if(!localStorage.getItem('access')){
      skipServerCartLoadRef.current=false;
      openAuth('signin',true);
      setMessage('Sign in to place your order. Your cart is saved.');
      return;
    }
    if(checkoutInFlight.current)return;
    checkoutInFlight.current=true;
    setCheckingOut(true);
    setMessage('');
    try{
      if(!checkoutKeyRef.current)checkoutKeyRef.current=crypto.randomUUID();
      const response=await api.post('/shop/checkout/',{items:cart.map(line=>({product:line.id,quantity:line.quantity})),location_id:location||undefined,idempotency_key:checkoutKeyRef.current});
      checkoutKeyRef.current=null;
      skipServerCartLoadRef.current=false;
      setMessage(`Order ${response.data.order_number} confirmed. Demo payment recorded.`);
      setCart([]);closeCart();loadOrders();
    }catch(error:any){
      if(error?.response?.status===401){
        skipServerCartLoadRef.current=false;
        setAccount(false);setAccountName('');setOrders([]);
        setMessage('Your session expired. Sign in to finish your order.');
        openAuth('signin',true);
      }else{
        setMessage(error?.response?.data?.detail||'Checkout failed. Your cart is still here. Try again.');
      }
    }finally{
      skipServerCartLoadRef.current=false;
      checkoutInFlight.current=false;
      setCheckingOut(false);
    }
  };

  const finishAuth=(result:AuthResult)=>{
    const resumeCheckout=pendingCheckoutRef.current;
    setAuthOpen(false);
    setPendingCheckout(false);
    pendingCheckoutRef.current=false;
    if(resumeCheckout&&cart.length)skipServerCartLoadRef.current=true;
    setAccount(true);
    setAccountName(result.displayName||'');
    setMessage(result.mergeError|| (result.mode==='signup'?`Account created. Welcome, ${result.displayName}.`:'Signed in successfully.'));
    if(resumeCheckout)void checkout();
  };

  const signOut=()=>{
    clearAuth();
    clearGuestCart();
    skipServerCartLoadRef.current=false;
    setAccount(false);setAccountName('');setOrders([]);setAccountMenuOpen(false);setAddressBookOpen(false);
    setCart([]);setWishlist([]);setNotice('');setCartMutating(false);setCartLoading(false);
    setMessage('Signed out. Your account details have been cleared.');
    window.requestAnimationFrame(()=>accountButtonRef.current?.focus());
  };

  const handleCartNavigate=(event:MouseEvent<HTMLAnchorElement>)=>{
    if(cartMutating){event.preventDefault();setNotice('Your cart is still updating. Please try again in a moment.');}
  };

  const promo=[
    {label:'Farm-fresh produce',caption:'Crisp picks for the week',emoji:'🥬',category:'Fruits',fallback:'fruits'},
    {label:'Dairy & breakfast',caption:'Milk, curd, eggs & more',emoji:'🥛',category:'Dairy',fallback:'milk'},
    {label:'Pantry staples',caption:'Rice, dal, flour, oil',emoji:'🌾',category:'Staples',fallback:'rice'},
    {label:'Snacks & drinks',caption:'Movie-night essentials',emoji:'🍿',category:'Snacks',fallback:'snacks'},
  ];
  const openPromo=(promoItem:typeof promo[number])=>{
    const match=(categoriesQuery.data||[]).find(item=>item.name.toLowerCase()===promoItem.category.toLowerCase());
    if(match)openCategory(match.id);
    else{setCategory('');setSearch(promoItem.fallback);scrollToCatalog();}
  };

  return <div className="store">
    <a className="sr-only store-skip" href="#store-catalog">Skip to products</a>
    <header className="store-header">
      <div className="store-header-row">
        <Link className="store-brand" to="/shop" onClick={()=>{setCategory('');setSearch('');window.scrollTo({top:0,behavior:'auto'});}}>
          <span className="store-logo" aria-hidden="true">🧺</span>
          <span>GroceryPilot<small>everyday essentials</small></span>
        </Link>
        <div className="store-location">
          <Icon name="pin"/>
          <div><small>Delivering to</small><LocationSelect customer value={location} onChange={setLocation}/></div>
        </div>
        <form className="store-search" role="search" onSubmit={event=>event.preventDefault()}>
          <Icon name="search"/>
          <input aria-label="Search groceries" type="search" placeholder="Search for milk, rice, snacks…" value={search} onChange={event=>setSearch(event.target.value)}/>
          {search&&<button type="button" className="search-clear" onClick={()=>setSearch('')} aria-label="Clear search"><Icon name="close"/></button>}
        </form>
        <div className="store-actions">
          <div className="account-menu-wrap" ref={accountMenuRef}>
            <button ref={accountButtonRef} type="button" className="account-button" onClick={()=>{if(account)setAccountMenuOpen(open=>!open);else openAuth('signin');}} aria-label={account?`Account menu${accountName?` for ${accountName}`:''}`:'Sign in or create an account'} aria-haspopup={account?'menu':undefined} aria-expanded={account?accountMenuOpen:undefined}>
              <Icon name="user"/><span>{account?(accountName||'Account'):'Sign in'}</span>
            </button>
            {account&&accountMenuOpen&&<div className="account-menu" role="menu" aria-label="Account menu">
              <div className="account-menu-head"><small>Signed in as</small><b>{accountName||'Customer'}</b></div>
                <Link to="/account?tab=profile" role="menuitem" className="account-menu-item" onClick={()=>setAccountMenuOpen(false)}>My Profile</Link><Link to="/account?tab=orders" role="menuitem" className="account-menu-item" onClick={()=>setAccountMenuOpen(false)}>My Orders</Link><Link to="/wishlist" role="menuitem" className="account-menu-item" onClick={()=>setAccountMenuOpen(false)}>Wishlist</Link><Link to="/account?tab=coupons" role="menuitem" className="account-menu-item" onClick={()=>setAccountMenuOpen(false)}>Coupons</Link><Link to="/account?tab=notifications" role="menuitem" className="account-menu-item" onClick={()=>setAccountMenuOpen(false)}>Notifications</Link><button type="button" role="menuitem" className="account-menu-item" onClick={()=>{setAccountMenuOpen(false);setAddressBookOpen(true);}}>Address book</button><button type="button" role="menuitem" className="account-menu-signout" onClick={signOut}>Logout</button>
            </div>}
          </div>
           <Link className="cart-button" to="/cart" onClick={handleCartNavigate} aria-label={cartCount?`Open cart, ${cartCount} item${cartCount===1?'':'s'}`:'Open cart'}>
            <Icon name="cart"/><span className="cart-button-copy"><b>{cartCount?`${cartCount} item${cartCount===1?'':'s'}`:'Cart'}</b><small>{money(cartTotal)}</small></span><span className="sr-only">Shopping cart</span>{cartCount>0&&<span className="cart-count-badge" aria-hidden="true">{cartCount>99?'99+':cartCount}</span>}
           </Link>
        </div>
      </div>
    </header>

    {message&&<div className="store-banner" role="status" aria-live="polite"><span>{message}</span><button type="button" onClick={()=>setMessage('')} aria-label="Dismiss message"><Icon name="close"/></button></div>}
    {notice&&<div className="store-toast" role="status" aria-live="polite"><span>{notice}</span><button type="button" onClick={()=>setNotice('')} aria-label="Dismiss notice"><Icon name="close"/></button></div>}

    <main className="store-main">
      {homeView&&<>
        <section className="store-hero" aria-labelledby="store-hero-title">
          <div className="hero-copy">
            <span className="store-eyebrow">Daily essentials, sorted</span>
            <h1 id="store-hero-title">Groceries at your door in minutes.</h1>
            <p>Fresh produce, dairy and pantry staples picked from your nearest store — with live availability.</p>
            <div className="hero-badges"><span>⚡ Quick delivery*</span><span>✓ Live stock</span><span>✓ Easy returns</span></div>
          </div>
          <div className="hero-art" aria-hidden="true">
            <span className="hero-tile tile-a">🥦</span><span className="hero-tile tile-b">🍅</span><span className="hero-tile tile-c">🥛</span><span className="hero-tile tile-d">🍞</span>
          </div>
        </section>

        <section className="promo-grid" aria-label="Featured collections">
          {promo.map(item=><button type="button" key={item.label} className="promo-tile" onClick={()=>openPromo(item)}>
            <span className="promo-emoji" aria-hidden="true">{item.emoji}</span>
            <span className="promo-copy"><b>{item.label}</b><small>{item.caption}</small></span>
            <span className="promo-arrow" aria-hidden="true"><Icon name="arrow"/></span>
          </button>)}
        </section>
      </>}

      <nav className="category-strip" aria-label="Shop by category">
        <button type="button" className={`category-chip${category===''?' active':''}`} aria-pressed={category===''} onClick={()=>setCategory('')}><span aria-hidden="true">✨</span>All</button>
        {(categoriesQuery.data||[]).filter(item=>item.active!==false).map(item=><button type="button" key={item.id} className={`category-chip${category===String(item.id)?' active':''}`} aria-pressed={category===String(item.id)} onClick={()=>openCategory(item.id)}><span aria-hidden="true">{categoryEmoji(item.name)}</span>{item.name}</button>)}
      </nav>
      {categoriesQuery.error&&<p className="inline-note">Categories are unavailable right now. Use search or retry shortly.</p>}

      <div id="store-catalog" ref={catalogRef} className="store-catalog">
        {!homeView&&<div className="catalog-heading"><h2>{heading}</h2><span>{items.length} item{items.length===1?'':'s'}</span></div>}

        {productsQuery.isLoading&&<SkeletonGrid/>}

        {productsQuery.error&&!productsQuery.isLoading&&<div className="state-panel" role="alert">
          <span className="state-emoji" aria-hidden="true">🧺</span>
          <h2>We couldn’t load the shelves</h2>
          <p>Check your connection and try again. Your cart is safe.</p>
          <button type="button" className="primary-action" onClick={()=>productsQuery.refetch()}>Retry products</button>
        </div>}

        {!productsQuery.isLoading&&!productsQuery.error&&items.length===0&&<div className="state-panel">
          <span className="state-emoji" aria-hidden="true">🔎</span>
          <h2>{debouncedSearch?'No matches found':'Nothing available here yet'}</h2>
          <p>{debouncedSearch?`We couldn’t find anything for “${debouncedSearch}”. Try a shorter or different search.`:'This location has no active products right now. Try another location or check back soon.'}</p>
          {(debouncedSearch||category)&&<button type="button" className="primary-action" onClick={()=>{setSearch('');setCategory('');}}>Browse all products</button>}
        </div>}

        {!productsQuery.isLoading&&!productsQuery.error&&items.length>0&&(homeView?groups.map(group=><section className="product-section" key={group.name} aria-labelledby={`category-${group.categoryId}`}>
          <div className="section-heading">
            <h2 id={`category-${group.categoryId}`}><span aria-hidden="true">{categoryEmoji(group.name)}</span>{group.name}</h2>
            <button type="button" className="see-all" onClick={()=>openCategory(group.categoryId)}>See all <Icon name="arrow"/></button>
          </div>
           <div className="product-grid">{group.items.slice(0,6).map(product=><ProductCard key={product.id} product={product} cartQuantity={quantityInCart(product.id)} onAdd={addToCart} onStep={stepQuantity} onOpen={setSelected} saved={wishlist.includes(product.id)} onWishlist={toggleWishlist} busy={cartMutating} disabled={cartLoading||cartMutating}/>)}</div>
        </section>):<div className="product-grid">{items.map(product=><ProductCard key={product.id} product={product} cartQuantity={quantityInCart(product.id)} onAdd={addToCart} onStep={stepQuantity} onOpen={setSelected} saved={wishlist.includes(product.id)} onWishlist={toggleWishlist} busy={cartMutating} disabled={cartLoading||cartMutating}/>)}</div>)}
      </div>
    </main>

    {cartCount>0&&<Link className="mobile-cart-bar" to="/cart" onClick={handleCartNavigate} aria-label={`View cart, ${cartCount} item${cartCount===1?'':'s'}`}>
      <span><b>{cartCount} item{cartCount===1?'':'s'}</b><small>{money(cartTotal)}</small></span><span>View cart <Icon name="arrow"/></span>
    </Link>}

    {selected&&<div className="product-modal" role="dialog" aria-modal="true" aria-labelledby="product-modal-title" onClick={event=>{if(event.target===event.currentTarget)setSelected(null);}}>
      <div className="product-modal-card">
        <button ref={modalCloseRef} type="button" className="icon-button modal-close" onClick={()=>setSelected(null)} aria-label="Close product details"><Icon name="close"/></button>
        <div className="modal-media" aria-hidden="true"><span>{productEmoji(selected)}</span>{selected.image&&<img src={selected.image} alt="" loading="lazy" onError={event=>{event.currentTarget.style.display='none';}}/>}</div>
        <div className="modal-copy">
           <span className="store-eyebrow">{selected.category_name}</span>
           <h2 id="product-modal-title">{selected.name}</h2>
           <button type="button" className={`wishlist-heart modal-wishlist${wishlist.includes(selected.id)?' saved':''}`} onClick={()=>toggleWishlist(selected)} aria-label="Toggle wishlist">{wishlist.includes(selected.id)?'♥':'♡'}</button>
          <p>{selected.brand?`${selected.brand} · `:''}{unitText(selected)}</p>
          <div className="modal-price"><b>{money(selected.selling_price)}</b><small>incl. {Number(selected.tax_rate||0)}% GST</small></div>
          <p className={`modal-stock ${stockOf(selected)<=0?'stock-out':'stock-in'}`}>{stockOf(selected)<=0?'Currently out of stock at this location.':`${quantityText(stockOf(selected))} available at this location.`}</p>
          {stockOf(selected)>0?<div className="modal-actions">{quantityInCart(selected.id)>0?<QuantityStepper product={selected} quantity={quantityInCart(selected.id)} onStep={stepQuantity} busy={cartMutating} disabled={cartLoading||cartMutating}/>:<button type="button" className="primary-action" disabled={cartMutating||cartLoading} onClick={()=>addToCart(selected)}>{cartMutating?'Saving…':'Add to cart'}</button>}</div>:<span className="unavailable-chip">Unavailable</span>}
        </div>
      </div>
    </div>}

    {authOpen&&<StoreAuthDialog initialMode={authMode} reason={pendingCheckout?'Sign in to finish your order. Your cart is saved.':undefined} onClose={closeAuth} onAuthenticated={finishAuth}/>} 
    {addressBookOpen&&<AddressBook onClose={()=>setAddressBookOpen(false)}/>} 
  </div>;
}
