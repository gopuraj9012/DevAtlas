using System;
using System.ServiceModel;
using System.ServiceModel.Activation;

namespace Calc.Web
{
    [AspNetCompatibilityRequirements(RequirementsMode = AspNetCompatibilityRequirementsMode.Allowed)]
    [ServiceBehavior(InstanceContextMode = InstanceContextMode.PerCall)]
    public class CalcService : ICalcService
    {
        public int Add(int a, int b)
        {
            return a + b;
        }

        public double Divide(double a, double b)
        {
            if (b == 0)
                throw new FaultException<string>("Cannot divide by zero", new FaultReason("Division by zero"));
            return a / b;
        }

        public Order GetOrder(int id)
        {
            return new Order { Id = id, Customer = "Contoso", Total = 42.5m };
        }

        public System.Collections.Generic.Dictionary<string, int> Stats()
        {
            return new System.Collections.Generic.Dictionary<string, int> { { "calls", 1 } };
        }
    }
}
