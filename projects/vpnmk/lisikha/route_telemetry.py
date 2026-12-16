"""Pure collector-bound metric conversion for the reference route selector.

No collector authentication, network, DB or live integration is provided here.
Call only after authenticating collectors and loading capacities/path membership
from an operator-owned registry. Client dictionaries are not authoritative.
NIC counters are host load observations, never personal billable byte counters.
"""
from dataclasses import dataclass
from datetime import datetime
import math,re
from typing import Mapping,Sequence
from .route_selection import Route,RouteMetrics,SelectionPolicy,TrafficMode

class TelemetryContractError(ValueError):pass
def need(value,code):
 if not value:raise TelemetryContractError(code)
def identity(value):
 need(isinstance(value,str)and re.fullmatch(r'[A-Za-z0-9_.:@/-]{1,160}',value) is not None,'bounded_collector_identity_required')
def integer(value):return type(value)is int and 0<=value<=(1<<64)-1
def aware(value):return isinstance(value,datetime)and value.tzinfo is not None

@dataclass(frozen=True)
class NodeCapacity:
 node_id:str
 collector_id:str
 interface_key:str
 connection_kind:str
 connection_capacity:int
 link_capacity_bps:int
 capacity_basis:str
 def __post_init__(self):
  for value in(self.node_id,self.collector_id,self.interface_key,self.connection_kind):identity(value)
  need(integer(self.connection_capacity)and self.connection_capacity>0 and integer(self.link_capacity_bps)and self.link_capacity_bps>0,'registered_positive_capacities_required')
  need(self.capacity_basis in('verified_provider_limit','controlled_measurement'),'virtual_nic_or_tariff_label_is_not_capacity_evidence')

@dataclass(frozen=True)
class NodeCounters:
 node_id:str
 collector_id:str
 boot_id:str
 interface_key:str
 connection_kind:str
 sequence:int
 measured_at:datetime
 cpu_total_ticks:int
 cpu_idle_ticks:int
 rx_total_bytes:int
 tx_total_bytes:int
 active_connections:int

@dataclass(frozen=True)
class TunnelLatency:
 account_id:str
 route_id:str
 mode:TrafficMode
 network_key:str
 config_digest:str
 collector_id:str
 measured_at:datetime
 latency_ms:float
 source:str='phone_tunnel_probe'

@dataclass(frozen=True)
class NodeMeasurement:
 node_id:str
 measured_at:datetime
 elapsed_seconds:float
 cpu_nonidle_fraction:float
 connection_fraction:float
 rx_bps:float
 tx_bps:float
 bandwidth_fraction:float

@dataclass(frozen=True)
class PathMeasurement:
 metrics:RouteMetrics
 nodes:tuple[NodeMeasurement,...]
 cpu_bottleneck_node:str
 connection_bottleneck_node:str
 bandwidth_bottleneck_node:str
 config_digest:str
 network_key:str
 live_collector_connected:bool=False

def measure_path(*,route:Route,network_key:str,capacities:Sequence[NodeCapacity],
                 previous:Mapping[str,NodeCounters],current:Mapping[str,NodeCounters],
                 latency:TunnelLatency,latency_collector_id:str,now:datetime,
                 policy:SelectionPolicy|None=None,maximum_sample_seconds:float=120)->PathMeasurement:
 """Aggregate bottleneck pressures across every registered hop, not just exit.

CPU fraction derives from /proc/stat deltas: total excludes separately reported
guest/guest_nice (already counted), idle includes idle+iowait. This is observed
non-idle fraction, not load average, free bandwidth or Xray leastLoad.
RX/TX are directional measured rates; a verified link limit is only a divisor.
"""
 policy=policy or SelectionPolicy();need(aware(now),'aware_observation_time_required');identity(network_key);identity(latency_collector_id)
 need(isinstance(maximum_sample_seconds,(int,float))and not isinstance(maximum_sample_seconds,bool)and math.isfinite(maximum_sample_seconds)and maximum_sample_seconds>0,'bounded_sample_window_required')
 ids=[c.node_id for c in capacities];need(ids and len(ids)==len(set(ids))and set(ids)==set(previous)==set(current),'complete_unique_registered_path_required')
 need(latency.account_id==route.account_id and latency.route_id==route.route_id and latency.mode==route.mode and isinstance(latency.mode,TrafficMode)and latency.config_digest==route.config_digest and latency.network_key==network_key and latency.collector_id==latency_collector_id and latency.source=='phone_tunnel_probe','latency_context_or_authority_mismatch')
 need(aware(latency.measured_at)and 0<=(now-latency.measured_at).total_seconds()<=policy.metrics_ttl_seconds,'fresh_phone_path_latency_required')
 need(isinstance(latency.latency_ms,(int,float))and not isinstance(latency.latency_ms,bool)and math.isfinite(latency.latency_ms)and latency.latency_ms>=0,'finite_phone_path_latency_required')
 rows=[]
 for spec in capacities:
  before,after=previous[spec.node_id],current[spec.node_id]
  for sample in(before,after):
   need(sample.node_id==spec.node_id and sample.collector_id==spec.collector_id and sample.interface_key==spec.interface_key and sample.connection_kind==spec.connection_kind,'node_collector_interface_or_counter_kind_mismatch');identity(sample.boot_id)
   need(aware(sample.measured_at),'aware_counter_timestamp_required')
   need(all(integer(v)for v in(sample.sequence,sample.cpu_total_ticks,sample.cpu_idle_ticks,sample.rx_total_bytes,sample.tx_total_bytes,sample.active_connections)),'nonnegative_integer_counter_required')
   need(sample.cpu_idle_ticks<=sample.cpu_total_ticks,'idle_exceeds_total_ticks')
  need(before.boot_id==after.boot_id and after.sequence>before.sequence,'reset_or_replay_requires_new_baseline')
  duration=(after.measured_at-before.measured_at).total_seconds();need(0<duration<=maximum_sample_seconds,'ordered_bounded_sample_window_required')
  need(0<=(now-after.measured_at).total_seconds()<=policy.metrics_ttl_seconds,'fresh_counter_sample_required')
  cpu=after.cpu_total_ticks-before.cpu_total_ticks;idle=after.cpu_idle_ticks-before.cpu_idle_ticks;rx=after.rx_total_bytes-before.rx_total_bytes;tx=after.tx_total_bytes-before.tx_total_bytes
  need(cpu>0 and 0<=idle<=cpu and rx>=0 and tx>=0,'counter_reset_or_inconsistent_cpu_delta')
  rx_bps=8*rx/duration;tx_bps=8*tx/duration
  rows.append(NodeMeasurement(spec.node_id,after.measured_at,duration,(cpu-idle)/cpu,after.active_connections/spec.connection_capacity,rx_bps,tx_bps,max(rx_bps,tx_bps)/spec.link_capacity_bps))
 cpu=max(rows,key=lambda r:r.cpu_nonidle_fraction);connections=max(rows,key=lambda r:r.connection_fraction);bandwidth=max(rows,key=lambda r:r.bandwidth_fraction);registered={s.node_id:s for s in capacities}
 # Each pressure may originate at a different shared relay/router/exit. Preserve
 # its provenance, instead of attributing all bottlenecks to the country node.
 conn=current[connections.node_id];cap=registered[connections.node_id];link=registered[bandwidth.node_id]
 metrics=RouteMetrics(route.route_id,min([latency.measured_at,*[r.measured_at for r in rows]]),latency.latency_ms,conn.active_connections,cap.connection_capacity,cpu.cpu_nonidle_fraction,bandwidth.rx_bps,bandwidth.tx_bps,link.link_capacity_bps)
 return PathMeasurement(metrics,tuple(rows),cpu.node_id,connections.node_id,bandwidth.node_id,route.config_digest,network_key)
