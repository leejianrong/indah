"""Stored ModelInfo documents for the Studio and the docs (no torch needed to show them).

Made once from small real torch models with random weights by indah.modelviz.inspect_model:
a digit CNN (1x28x28) and one transformer block (16 tokens of width 32).
"""

CNN = '{"format":"indah.modelinfo","version":1,"root":{"name":"","type":"Sequential","params":9098,"trainable":9098,"param_shapes":{},"children":[{"name":"0","type":"Conv2d","params":80,"trainable":80,"param_shapes":{"weight":[8,1,3,3],"bias":[8]},"children":[],"call":0,"in_shapes":[[1,1,28,28]],"out_shapes":[[1,8,28,28]]},{"name":"1","type":"ReLU","params":0,"trainable":0,"param_shapes":{},"children":[],"call":1,"in_shapes":[[1,8,28,28]],"out_shapes":[[1,8,28,28]]},{"name":"2","type":"MaxPool2d","params":0,"trainable":0,"param_shapes":{},"children":[],"call":2,"in_shapes":[[1,8,28,28]],"out_shapes":[[1,8,14,14]]},{"name":"3","type":"Conv2d","params":1168,"trainable":1168,"param_shapes":{"weight":[16,8,3,3],"bias":[16]},"children":[],"call":3,"in_shapes":[[1,8,14,14]],"out_shapes":[[1,16,14,14]]},{"name":"4","type":"ReLU","params":0,"trainable":0,"param_shapes":{},"children":[],"call":4,"in_shapes":[[1,16,14,14]],"out_shapes":[[1,16,14,14]]},{"name":"5","type":"MaxPool2d","params":0,"trainable":0,"param_shapes":{},"children":[],"call":5,"in_shapes":[[1,16,14,14]],"out_shapes":[[1,16,7,7]]},{"name":"6","type":"Flatten","params":0,"trainable":0,"param_shapes":{},"children":[],"call":6,"in_shapes":[[1,16,7,7]],"out_shapes":[[1,784]]},{"name":"7","type":"Linear","params":7850,"trainable":7850,"param_shapes":{"weight":[10,784],"bias":[10]},"children":[],"call":7,"in_shapes":[[1,784]],"out_shapes":[[1,10]]}],"call":8,"in_shapes":[[1,1,28,28]],"out_shapes":[[1,10]]}}'

TRANSFORMER_BLOCK = '{"format":"indah.modelinfo","version":1,"root":{"name":"","type":"Block","params":12704,"trainable":12704,"param_shapes":{},"children":[{"name":"norm1","type":"LayerNorm","params":64,"trainable":64,"param_shapes":{"weight":[32],"bias":[32]},"children":[],"call":0,"in_shapes":[[1,16,32]],"out_shapes":[[1,16,32]]},{"name":"attn","type":"MultiheadAttention","params":4224,"trainable":4224,"param_shapes":{"in_proj_weight":[96,32],"in_proj_bias":[96]},"children":[{"name":"attn.out_proj","type":"NonDynamicallyQuantizableLinear","params":1056,"trainable":1056,"param_shapes":{"weight":[32,32],"bias":[32]},"children":[]}],"call":1,"in_shapes":[[1,16,32],[1,16,32],[1,16,32]],"out_shapes":[[1,16,32]]},{"name":"norm2","type":"LayerNorm","params":64,"trainable":64,"param_shapes":{"weight":[32],"bias":[32]},"children":[],"call":2,"in_shapes":[[1,16,32]],"out_shapes":[[1,16,32]]},{"name":"mlp","type":"Sequential","params":8352,"trainable":8352,"param_shapes":{},"children":[{"name":"mlp.0","type":"Linear","params":4224,"trainable":4224,"param_shapes":{"weight":[128,32],"bias":[128]},"children":[],"call":3,"in_shapes":[[1,16,32]],"out_shapes":[[1,16,128]]},{"name":"mlp.1","type":"GELU","params":0,"trainable":0,"param_shapes":{},"children":[],"call":4,"in_shapes":[[1,16,128]],"out_shapes":[[1,16,128]]},{"name":"mlp.2","type":"Linear","params":4128,"trainable":4128,"param_shapes":{"weight":[32,128],"bias":[32]},"children":[],"call":5,"in_shapes":[[1,16,128]],"out_shapes":[[1,16,32]]}],"call":6,"in_shapes":[[1,16,32]],"out_shapes":[[1,16,32]]}],"call":7,"in_shapes":[[1,16,32]],"out_shapes":[[1,16,32]]}}'


SYNTHETIC_LAYERS = ["conv1", "conv2", "conv3", "fc1", "fc2"]


def synthetic_record(i: int, every: int = 10) -> dict:
    """The i-th sampled step of an invented run, as a TrainingProbe would publish it.

    A pure function of ``i`` (no random state), so every viewer sees the same run: the loss falls,
    gradients shrink towards the early layers, and dead channels creep up in the middle.
    """
    import math

    layers = {}
    for k, name in enumerate(SYNTHETIC_LAYERS):
        wobble = 1 + 0.25 * math.sin(i * 0.9 + k)
        layers[name] = {
            "mean": 0.1 * k,
            "std": round((0.8 + 0.2 * k) * wobble / (1 + i / 60), 4),
            "absmax": 3.0,
            "zero": 0.0,
            "min": -1.0,
            "max": 2.0,
            "dead": round(min(0.9, 0.02 * i * (k % 3) / 4), 4),
            "hist": [1, 4, 9, 4, 1],
            "grad": round(
                10 ** (-1.2 - 0.6 * (len(SYNTHETIC_LAYERS) - 1 - k)) * wobble / (1 + i / 80), 8
            ),
        }
    return {
        "step": i * every,
        "loss": round(2.3 * math.exp(-i / 25) + 0.1 + 0.03 * math.sin(i), 4),
        "lr": 0.01,
        "bins": 5,
        "layers": layers,
    }


def synthetic_info():
    """A ModelInfo whose five layers are the ones synthetic_record reports on."""
    from indah.modelviz import ModelInfo

    def leaf(name, kind, params):
        return {
            "name": name,
            "type": kind,
            "params": params,
            "trainable": params,
            "param_shapes": {},
            "children": [],
        }

    kids = [
        leaf("conv1", "Conv2d", 80),
        leaf("conv2", "Conv2d", 1168),
        leaf("conv3", "Conv2d", 2320),
        leaf("fc1", "Linear", 30000),
        leaf("fc2", "Linear", 1290),
    ]
    root = {**leaf("", "Net", sum(k["params"] for k in kids)), "children": kids}
    return ModelInfo(root)
