"""Behavioral checks for the paper's abstract-memory reference algorithms."""
import itertools
import unittest
from fractions import Fraction
from peel_oblivious import Header, Mem, build, prepare, recover, run, merge_records
from density_bound import exact_density
import random
import peel_records as pr

class TableTests(unittest.TestCase):
    def test_ordered_payload_regression(self):
        abort,valid,_,_=run([4,5,6,7],32,32,4,32,1,0)
        self.assertFalse(abort);self.assertTrue(valid)

    def test_fixed_trace_through_abort_and_payload_join(self):
        traces=set();outcomes=[]
        for items in [[],[(0,1,0,1)],[(i,4,0,1) for i in range(3)],
                      [(i,1,0,1) for i in range(12)]]:
            d,p=prepare(items,16,32);mem=Mem();abort,bins=build(d,p,4,8,1,mem)
            traces.add(mem.h.hexdigest());outcomes.append(abort)
            if not abort:self.assertEqual(set(recover(bins)),{i for i,_,_,_ in items})
        self.assertEqual(outcomes,[False,False,True,True]);self.assertEqual(len(traces),1)

    def test_merge_length_changes(self):
        old=[Header(1,4),'a','b','c',Header(2,2),'x',None,None]
        sources=[[Header(1,2),'new',None,None],old]
        mem=Mem();abort,merged=merge_records(sources,8,mem)
        self.assertFalse(abort)
        self.assertEqual(merged,[Header(1,2),'new',Header(2,2),'x',None,None,None,None])
        other=[[Header(2,4),'u','v','w'],old]
        mem2=Mem();abort,merged=merge_records(other,8,mem2)
        self.assertFalse(abort)
        self.assertEqual(merged,[Header(1,4),'a','b','c',Header(2,4),'u','v','w'])
        self.assertEqual(mem.h.hexdigest(),mem2.h.hexdigest())
        mem3=Mem();abort,_=merge_records(other,4,mem3)
        self.assertTrue(abort)

    def test_exhaustive_small_density_and_peeling(self):
        # All 3-edge, 3-bin weighted multigraphs. An exact probability check
        # has both failures and successes, unlike the old impossible event.
        pairs=list(itertools.combinations(range(3),2));bad=0
        for edges in itertools.product(pairs,repeat=3):
            rho=exact_density([2,2,2],edges,3)
            bad += rho>2
            for weights in itertools.product([1,2],repeat=3):
                density=exact_density(weights,edges,3)
                beta=int(3*density)+1
                items=[(i,w,*ab) for i,(w,ab) in enumerate(zip(weights,edges))]
                d,p=prepare(items,6,6);mem=Mem();abort,bins=build(d,p,3,beta,.5,mem)
                self.assertFalse(abort);self.assertEqual(len(recover(bins)),3)
        self.assertEqual(Fraction(bad,27),Fraction(1,9))

class RecordBuildTests(unittest.TestCase):
    def test_compact_and_expand_are_inverse(self):
        rng=random.Random(1)
        for n in [1,2,3,7,8,13,32,50]:
            for _ in range(40):
                keep=[rng.random()<rng.random() for _ in range(n)]
                mem=Mem();mem.arrays['A']=[pr.cell(pos=i) if k else pr.dummy() for i,k in enumerate(keep)]
                count=pr.compact(mem,'A',n)
                got=[c['pos'] for c in mem.arrays['A'] if c['real']]
                self.assertEqual(got,[i for i,k in enumerate(keep) if k])
                self.assertTrue(all(c['real'] for c in mem.arrays['A'][:count]))
                pr.expand(mem,'A',n,lambda c:c['pos'])
                self.assertEqual([c['real'] for c in mem.arrays['A']],keep)

    def build(self,sources,n_in,n_max,M,C,beta,eps,seed=0):
        keys={x.key for s in sources for x in s if isinstance(x,Header)}
        table=pr.hashes(keys,C,seed);mem=Mem()
        abort,bins=pr.build(sources,n_in,n_max,M,C,beta,eps,table.get,mem)
        return abort,bins,table,mem.h.hexdigest()

    def test_merge_keeps_newest_copy(self):
        new=pr.source([(1,2),(5,3)],8);mid=pr.source([(2,4),(1,7)],16);old=pr.source([(1,4),(2,2),(3,1)],16)
        abort,bins,table,_=self.build([new,mid,old],8,8,16,4,24,1)
        self.assertFalse(abort)
        self.assertTrue(pr.check(bins,{1:2,5:3,2:4,3:1},table))

    def test_later_copy_in_one_source_is_newer(self):
        buf=pr.source([(1,2),(5,3),(1,5),(5,1)],16);old=pr.source([(1,4),(2,2)],8)
        abort,bins,table,_=self.build([buf,old],8,8,16,4,24,1)
        self.assertFalse(abort)
        self.assertTrue(pr.check(bins,{1:5,5:1,2:2},table))

    def test_random_instances(self):
        rng=random.Random(7)
        for trial in range(60):
            B=rng.choice([1,4,9]);C=rng.choice([4,8]);n=rng.randrange(0,25)
            ws={k:rng.randint(1,B) for k in range(n)}
            sources=[];expected={}
            for a in range(rng.randint(1,3)):
                ks=[k for k in ws if rng.random()<.5] if a else list(ws)
                items=[(k,rng.randint(1,B)) for k in ks]
                for k,w in items:expected.setdefault(k,w)
                sources.append(pr.source(items,256))
            total=sum(expected.values());beta=max(4*B,4*(total//C+B))
            abort,bins,table,_=self.build(sources,80,32,256,C,beta,1,trial)
            self.assertFalse(abort);self.assertTrue(pr.check(bins,expected,table))

    def test_fixed_trace_through_aborts(self):
        cases={'empty':[[]]*2,'ok':[[(1,3),(2,4)],[(1,8),(3,2)]],
               'too many copies':[[(k,1) for k in range(9)],[(k,1) for k in range(9)]],
               'too many keys':[[(k,1) for k in range(8)],[(k+8,1) for k in range(4)]],
               'too long':[[(k,8) for k in range(4)],[(k+4,8) for k in range(3)]],
               'overfull bins':[[(k,8) for k in range(3)],[]]}
        traces=set();aborts={}
        for name,items in cases.items():
            C,beta=(2,16) if name=='overfull bins' else (4,32)
            srcs=[pr.source(x,32) for x in items]
            abort,bins,table,trace=self.build(srcs,16,10,48,C,beta,1)
            aborts[name]=abort
            if name!='overfull bins':traces.add(trace)
        self.assertEqual(aborts,{'empty':False,'ok':False,'too many copies':True,
                                 'too many keys':True,'too long':True,'overfull bins':True})
        self.assertEqual(len(traces),1)

if __name__=='__main__':unittest.main()
