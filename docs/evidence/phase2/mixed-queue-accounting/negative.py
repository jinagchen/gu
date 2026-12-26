from verify import *
import subprocess
def test(i):
 rows=[(1,8),(2,8)];p=[(1,6),(3,7)]
 def require(x):assert x
 if i==1:identity(tags[0],'A','mix-95')
 if i==2:identity(tags[0],'B','mix-80')
 if i==3:stamps(2,2,rows[:1])
 if i==4:stamps(2,2,rows+rows[:1])
 if i==5:
  taken=[(1,4),(7,9)];freed=[10,6]
  for j,((x,y),z) in enumerate(zip(taken,freed)):
   lifecycle(x,y,z,1,1,1)
   if j:require(freed[j-1]<=x)
 if i==6:lifecycle(1,2,3,0,0,0)
 if i==7:lifecycle(1,2,2,1,1,1)
 if i==8:lifecycle(1,3,2,1,1,1)
 if i==9:checkbusy(9)
 if i==10:require(measure([(0,4),(4,6)])==4+2+1)
 if i==11:require(measure(p)==sum(b-a for a,b in p))
 if i==12:require(visible([(3,8)],5)==1)
 if i==13:
  x=(1,{1:('w1',1,'a')});y=(1,{1:('w2',1,'b')});require(x==y)
 if i==14:require(common([(1,5)],5,9)==0)
 if i==15:require(not any(a<4<=b for a,b in p))
 if i==16:join_arm([('B',93),('B',93)])
 if i==17:join_arm([])
 if i==18:require(half([(0,20*M-1,2),(20*M,30*M,8)],4,0) is None and half([(0,20*M,2)],4,0)==0)
 if i==19:
  a=half([],2,0);b=half([(499*M,500*M,0)],2,0)
  require(a is b is None and bounded(a)==bounded(b)==480*M)
if __name__=='__main__':
 if sys.argv[1]=='case':
  try:test(int(sys.argv[2]))
  except AssertionError:sys.exit(3)
 else:
  n=Path(sys.argv[1]);labels='mix95 arm_swap event_loss duplicate slot_cycle slot0 release_as_return early_return over8 double_count duplicate_intersection commit_visibility different_mapping right_endpoint crossing reuse_pair zero_pairs short_half both_censored'.split()
  with (n/'audit/negative.csv').open('x',newline='') as f:
   w=csv.writer(f);w.writerow(['id','case','expected','actual','pass','exit'])
   for i,label in enumerate(labels,1):
    expected=0 if i in (14,17,18,19) else 3
    rc=subprocess.run([sys.executable,'-B','-X','utf8',__file__,'case',str(i)]).returncode
    w.writerow([i,label,'accept' if not expected else 'reject','accept' if not rc else 'reject' if rc==3 else 'error',rc==expected,rc]);assert rc==expected
  print('NEGATIVE 19/19')
