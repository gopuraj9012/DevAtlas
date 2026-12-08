using System.ServiceModel;

namespace Calc.Web
{
    [ServiceContract(Namespace = "http://contoso.com/calc")]
    public interface ICalcService
    {
        [OperationContract]
        int Add(int a, int b);

        [OperationContract]
        [FaultContract(typeof(string))]
        double Divide(double a, double b);

        [OperationContract]
        Order GetOrder(int id);

        [OperationContract]
        System.Collections.Generic.Dictionary<string, int> Stats();
    }
}
