"""Create a disposable, entirely synthetic set of exports for the offline example."""
import argparse
from decimal import Decimal
from pathlib import Path


def create_demo(folder):
    """Create a new replay directory. Never merge with existing job data."""
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=False)
    evidence = root / "evidence"

    def write(name, lines):
        path = evidence / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    values = [Decimal(10) * Decimal("1.001") ** n for n in range(3)]
    rows = [f"{i},{v.normalize():f}" for i, v in enumerate(values, 1)]
    write("box/native.csv", ['"Pass []","re(Mode(1))/1e9 []"', *rows, "4,nan"])
    write("box/native.eig", [
        "# Synthetic data for offline tests", "# Design: Cavity",
        "# Solution: Adaptive : LastAdaptive", "# Mode     Frequency (GHz)    Q",
        f"1  {values[-1].normalize():f}   0",
    ])
    convergence = ["$begin 'EMConvergenceData'", "IsConverged=true"]
    for i in range(1, len(values) + 1):
        convergence.extend(["$begin 'QuantityValues'", f"PassNo={i}"])
        if i > 1:
            convergence.append("MaxDeltaFreq(0.1, 0)")
        convergence.append("$end 'QuantityValues'")
    write("box/convergence.EMConvData", [*convergence, "$end 'EMConvergenceData'"])

    # Reverse columns deliberately to exercise net alignment.
    write("capacitor/matrix.csv", [
        "Design Variation: nominal", "Static:LastAdaptive", "Problem Type: C",
        "C Units:fF, G Units:mSie", "Reduce Matrix: Original", "Frequency: 1GHz", "",
        "Capacitance Matrix", ",B,A,", "A,-1,4", "B,3,-1", "",
        "Conductance Matrix", ",B,A,", "A,0,0", "B,0,0",
    ])
    write("response/report.csv", ["GHz,dB", "1,-15", "2,-18"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory for synthetic exports")
    args = parser.parse_args()
    try:
        create_demo(args.directory)
    except FileExistsError:
        parser.error("The destination already exists. Choose a new directory.")
