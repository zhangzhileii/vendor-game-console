export const slots = ['normal','demo'].flatMap(mode =>
  Array.from({length:mode==='normal'?10:5},(_,i)=>({
    id:'sds_fp_'+mode+'_'+String(i+1).padStart(2,'0'), mode
  })));
export const paths = ['verifySession','cashGet','cashTransferInOut'].map(n=>'/api/v1/callbacks/fp/'+n);
