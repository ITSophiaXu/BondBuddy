/** Local test profiles require explicit ports; unknown names never reuse a live profile. */
const legacy={
  '20261012':[5178,3018,55438,10018],
  'update-20261020':[5190,3020,55440,10020],
  'review-20261020':[5191,3021,15441,10021],
  'projects-20261020':[5193,3023,15443,10023],
  'files-20261021':[5194,3024,15444,10024],
  'integrity-20261021':[5195,3025,15445,10025],
  'qa-20261021':[5197,3027,15447,10027],
  'direct-20261125':[5203,3033,15453,10033],
  'batch-20261130':[5204,3034,15454,10034]
};
export function isolationProfile(instance,portBase){
  let values=legacy[instance],known=Boolean(values);
  if(!known){
    const base=Number(portBase);
    if(!/^validation-[a-z0-9][a-z0-9-]{0,31}$/.test(instance)||!Number.isSafeInteger(base)||base<1024||base>60000)
      throw Error('New local validation instance requires a safe name and explicit local port base');
    values=[base,base+1,base+2,base+3];
    if(values.some(value=>Object.values(legacy).some(ports=>ports.includes(value))))throw Error('Validation ports overlap an existing local profile');
  }
  const [web,api,postgres,blob]=values;
  return {known,direct:!known||['direct-20261125','batch-20261130'].includes(instance),ports:{web,api,postgres,blob},database:'bb_integration_'+instance.replaceAll('-','_')};
}
