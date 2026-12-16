"""Optional model training. The application already includes trained weights."""
from pathlib import Path
import os
import sys
os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from sklearn.neural_network import MLPRegressor
from matting import features

def dataset(rng, n):
    g = rng.uniform(.13, 1, (n, 1)).astype('f')
    backdrop = np.column_stack((g[:,0]*rng.uniform(.015,.64,n),g[:,0],g[:,0]*rng.uniform(.015,.62,n)))
    fg = rng.uniform(.0,1,(n,3))
    neutral = rng.random(n) < .40
    v = rng.uniform(0,1,neutral.sum())
    fg[neutral] = v[:,None]+rng.normal(0,.028,(len(v),3))
    fg = np.clip(fg,0,1)
    # Reduce the number of ambiguous green-on-green observations.
    fg[:,1] = np.minimum(fg[:,1], np.maximum(fg[:,0],fg[:,2])+.06)
    alpha = rng.uniform(0,1,(n,1))
    alpha[rng.random(n)<.16] = 0
    alpha[rng.random(n)<.18] = 1
    noise = rng.uniform(.001,.022,(n,1))
    comp = np.clip(fg*alpha + backdrop*(1-alpha) + rng.normal(0,1,(n,3))*noise,0,1)
    bg_est = np.clip(backdrop*rng.normal(1,.085,(n,1)) + rng.normal(0,.020,(n,3)),0,1)
    fg_est = np.clip(fg*rng.normal(1,.10,(n,1)) + rng.normal(0,1,(n,3))*rng.uniform(.008,.112,(n,1)),0,1)
    return features(comp.astype('f'),bg_est.astype('f'),fg_est.astype('f')), alpha[:,0].astype('f')

rng=np.random.default_rng(38051)
X,y=dataset(rng,320000)
net=MLPRegressor(hidden_layer_sizes=(24,16), activation='relu', batch_size=1024, max_iter=75,
                 early_stopping=True, n_iter_no_change=8, tol=1e-6, random_state=38)
net.fit(X,y)
v,t=dataset(rng,40000)
print('epochs', net.n_iter_, 'synthetic held-out MAE',abs(net.predict(v).clip(0,1)-t).mean())
params={p+str(i):a.astype('f') for p,items in [('w',net.coefs_),('b',net.intercepts_)] for i,a in enumerate(items)}
np.savez_compressed(Path(__file__).with_name('edge_matte.npz'),**params)
