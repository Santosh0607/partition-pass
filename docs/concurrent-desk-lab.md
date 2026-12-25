# Four offline desks, one fixed budget

Run `python concurrent_lab.py` at the repository root. Python standard library
only; test with `python -m unittest -v test_concurrent_lab`. The command uses
fresh temporary SQLite files, never accepts your data, and prints JSON with
machine conditions, process IDs and the checked per-desk outcomes.

**Question:** With 32 single-seat requests and 32 seats, does moving the same
demand between offline desks change admissions when the desks are independent
processes? The authority allocates eight seats to each of four desks, then takes
no part in sales. Each spawned process uses its own SQLite database. After its
first spend, it waits for all other desks to finish their own first spend before
any desk attempts a second one. This establishes interleaved work across four
process lifetimes, not simultaneous SQLite commits or CPU parallelism.

| Attempts at desks 0/1/2/3 | Admitted | Refused | Free after settlement |
|---|---:|---:|---:|
| 8 / 8 / 8 / 8 | 32 | 0 | 0 |
| 14 / 8 / 6 / 4 | 26 | 6 | 6 |

After the workers have sealed and exited, the authority still knows of zero
spends for every grant. The driver then submits records round-robin (in order
within each grant), resubmits each CLOSE event once and checks that the same
receipt comes back. It also checks each grant and the free pool. A rights-strapped desk cannot borrow idle rights while
offline: in the second case desk 0 refuses six requests while desks 2 and 3
return two and four seats. The oracle derives the expected outcome of *each*
request and the exact event sequence from the assigned budget and the workload.

Unlike the serial benchmark, this is a local multi-process **correctness
experiment**. Workloads are fixed, the barrier is deliberate, there is no
network, synchronization is replayed sequentially, and the result does not
establish throughput, power-loss safety, resistance to a malicious desk, or
production behavior. The tested environment is reported in each run.
