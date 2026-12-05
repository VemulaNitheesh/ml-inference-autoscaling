# Multi-node kind cluster: 1 control-plane + 3 workers (3 schedulable nodes).
# HOST_IP is the address of the machine running kind; it lets a load generator on ANOTHER machine
# reach the Kubernetes API (kubectl) and the NodePort service (30080).
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  apiServerAddress: "0.0.0.0"
  apiServerPort: 6443
nodes:
  - role: control-plane
    kubeadmConfigPatches:
      - |
        kind: ClusterConfiguration
        apiServer:
          certSANs: ["@@HOST_IP@@", "127.0.0.1", "localhost"]
  - role: worker
    extraPortMappings:
      - containerPort: 30080      # NodePort of the ml-inference service
        hostPort: 30080
        listenAddress: "0.0.0.0"
  - role: worker
  - role: worker
