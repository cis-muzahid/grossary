import axios from 'axios';

export const api=axios.create({baseURL:import.meta.env.VITE_API_URL||'/api'});

export function clearAuth(){
  localStorage.removeItem('access');
  localStorage.removeItem('refresh');
  window.dispatchEvent(new Event('auth-change'));
}

export function storeTokens(access:string,refresh?:string){
  localStorage.setItem('access',access);
  if(refresh)localStorage.setItem('refresh',refresh);else localStorage.removeItem('refresh');
  window.dispatchEvent(new Event('auth-change'));
}

api.interceptors.request.use(c=>{const token=localStorage.getItem('access'); if(token)c.headers.Authorization=`Bearer ${token}`; return c});
api.interceptors.response.use(r=>r,e=>{
  const url=String(e.config?.url||'');
  if(e.response?.status===401&&!url.includes('/auth/token/')&&localStorage.getItem('access'))clearAuth();
  return Promise.reject(e);
});

export async function login(username:string,password:string){
  const {data}=await api.post('/auth/token/',{username,password});
  storeTokens(data.access,data.refresh);
  return data;
}

export async function signupCustomer(payload:{name:string;mobile:string;username:string;password:string}){
  const {data}=await api.post('/shop/signup/',payload);
  storeTokens(data.access,data.refresh);
  return data;
}

export type GuestCartLine={product:number;quantity:number};
const GUEST_CART_KEY='grocerypilot.guest-cart';
export function readGuestCart():GuestCartLine[]{try{return JSON.parse(localStorage.getItem(GUEST_CART_KEY)||'[]')}catch{return []}}
export function writeGuestCart(lines:GuestCartLine[]){const filtered=lines.filter(line=>line.quantity>0);if(!filtered.length){localStorage.removeItem(GUEST_CART_KEY);return;}localStorage.setItem(GUEST_CART_KEY,JSON.stringify(filtered));}
export function clearGuestCart(){localStorage.removeItem(GUEST_CART_KEY);}
export async function mergeGuestCart(locationId?:string){
  const items=readGuestCart();
  if(!items.length)return {merged:false};
  const mergeId=localStorage.getItem('grocerypilot.cart-merge-id')||crypto.randomUUID();
  localStorage.setItem('grocerypilot.cart-merge-id',mergeId);
  const {data}=await api.post('/shop/cart/merge/',{items,merge_id:mergeId,location_id:locationId||undefined});
  clearGuestCart();
  localStorage.removeItem('grocerypilot.cart-merge-id');
  return {merged:true,data};
}
